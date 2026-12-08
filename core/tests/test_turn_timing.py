"""返事の時間の計測(turn_timing.py)と、観測ログへの保存・声の時間の書き足し・モデルの状態の問い合わせ。"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.llm.openai_compat import OpenAICompatClient
from sentinel_core.settings import Settings
from sentinel_core.turn_timing import TurnTimer, summary_line
from tests.test_voice import FakeTTS, TwoSentenceLLM, collect_until

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}


class FakeClock:
    """手で進める時計(秒)。"""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_marks_keep_first_time_and_spans_add_up():
    clock = FakeClock()
    t = TurnTimer(clock)
    clock.now += 0.2
    t.mark("first_token")
    clock.now += 0.3
    t.mark("first_token")  # 2回目は無視される(最初の時刻が知りたい)
    with t.span("recall"):
        clock.now += 0.05
    with t.span("recall"):
        clock.now += 0.05
    t.add_span("search", 700)
    t.info["loaded"] = False
    d = t.as_dict()
    assert d["marks"] == {"first_token": 200}
    assert d["spans"] == {"recall": 100, "search": 700}
    assert d["loaded"] is False


def test_summary_line_shows_llm_wait_and_model_state():
    line = summary_line(
        {
            "marks": {"prompt": 150, "llm_first": 2150, "first_token": 2160},
            "spans": {"recall": 120},
            "loaded": False,
            "gpu_percent": 82,
        }
    )
    assert "記憶 120ms" in line
    assert "LLM最初の字 @2150ms(待ち 2000ms)" in line
    assert "モデル未読み込み" in line and "GPU 82%" in line


def test_turn_timings_saved_and_voice_added_after_audio_done(tmp_path: Path):
    """返事の段階ごとの時間が観測ログに残り、声の時間は読み上げのあとに書き足される。"""
    settings = Settings.load(data_dir=tmp_path)
    app = create_app(settings=settings, token=TOKEN, dev=True, llm=TwoSentenceLLM(), tts=FakeTTS())
    with TestClient(app) as c:
        c.patch("/v1/voice", headers=H, json={"enabled": True, "speaker_id": 14})
        with c.websocket_connect(f"/v1/stream?token={TOKEN}") as ws:
            c.post("/v1/chat", headers=H, json={"content": "ただいま"})
            collect_until(ws, "audio_done")
        # 書き足しは audio_done を送った直後。少しだけ待って読む
        rows: list[dict] = []
        for _ in range(50):
            rows = app.state.store.recent_timings(5)
            if rows and "first_audio" in rows[0]["timings"]["marks"]:
                break
            time.sleep(0.02)
    assert len(rows) == 1
    tm = rows[0]["timings"]
    marks, spans = tm["marks"], tm["spans"]
    # 並び順: 送る文の完成 → LLM の最初のかけら → 画面に最初の字 → 生成おわり → 合計
    assert marks["prompt"] <= marks["llm_first"] <= marks["first_token"] <= marks["llm_done"]
    assert marks["llm_done"] <= marks["total"]
    assert {"history", "recall", "affect", "save"} <= spans.keys()
    # 声: 2文とも合成し、最初の声と声おわりの時刻がある
    assert "tts_first" in spans and spans["tts_total"] >= spans["tts_first"]
    assert marks["first_audio"] <= marks["audio_done"]
    # 偽物の LLM は model_status を持たないので、モデルの状態は入らない
    assert "loaded" not in tm


def _ps_client(payload: dict) -> OpenAICompatClient:
    """/api/ps に payload を返す偽のサーバーにつないだクライアント。"""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/ps"
        return httpx.Response(200, json=payload)

    client = OpenAICompatClient("http://ollama.test/v1", "eva")
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return client


def test_model_status_reads_ollama_ps():
    payload = {
        "models": [
            {"name": "embeddinggemma:latest", "size": 600, "size_vram": 0},
            {"name": "eva:latest", "size": 1000, "size_vram": 750, "context_length": 8192},
        ]
    }

    async def run() -> tuple:
        client = _ps_client(payload)
        try:
            return await client.model_status("eva"), await client.model_status("gemma4:e4b")
        finally:
            await client.aclose()

    eva, other = asyncio.run(run())
    # タグを省いた "eva" も "eva:latest" と同じものとして見つける。VRAM に 75% だけ載っている
    assert eva == {"loaded": True, "gpu_percent": 75, "context_length": 8192, "others_loaded": 1}
    assert other == {"loaded": False, "gpu_percent": None, "others_loaded": 2}


def test_model_status_none_when_server_is_not_ollama():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    async def run():
        client = OpenAICompatClient("http://other.test/v1", "x")
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            return await client.model_status()
        finally:
            await client.aclose()

    assert asyncio.run(run()) is None
