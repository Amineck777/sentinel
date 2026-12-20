"""起動の進み具合とエヴァの先読み(ADR 0127)のテスト。本物の Ollama・VOICEVOX は使わない。"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.db import Store
from sentinel_core.llm.openai_compat import OpenAICompatClient
from sentinel_core.settings import Settings
from sentinel_core.startup import WARMUP_KEY, StartupConfig, StartupService

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}


def _service(tmp_path: Path, llm, voice, warmup: bool = True) -> StartupService:
    return StartupService(Store(tmp_path / "s.db"), StartupConfig(warmup=warmup), llm, voice)


def _ok(result: str, delay: float = 0.0):
    async def fn() -> str:
        await asyncio.sleep(delay)
        return result

    return fn


def _stage(svc: StartupService, sid: str) -> dict[str, str]:
    return next(s for s in svc.status()["stages"] if s["id"] == sid)


def _run_until_done(svc: StartupService) -> None:
    async def go() -> None:
        svc.memory_ready()
        svc.start()
        for _ in range(200):
            if svc.status()["done"]:
                return
            await asyncio.sleep(0.01)

    asyncio.run(go())


# --- 係そのもの ---


def test_first_only_core_is_done(tmp_path):
    # 窓口が答えられた時点でコアは起きているので、最初から「済み」。ほかはまだ
    svc = _service(tmp_path, _ok("ok"), _ok("ok"))
    st = svc.status()
    assert [s["state"] for s in st["stages"]] == ["ok", "waiting", "waiting"]
    assert st["done"] is False
    assert st["timing"] == {
        "offer_skip_after_sec": 20.0,
        "open_after_sec": 40.0,
        "min_show_sec": 1.2,
    }


def test_warm_up_ok_finishes_all_stages(tmp_path):
    svc = _service(tmp_path, _ok("ok"), _ok("ok"))
    _run_until_done(svc)
    assert [s["state"] for s in svc.status()["stages"]] == ["ok", "ok", "ok"]
    assert svc.warmup_seconds is not None


def test_detail_switches_to_voice_after_llm(tmp_path):
    # LLM が先に済んで声がまだのときは、下の行が「声を準備中」に変わる
    svc = _service(tmp_path, _ok("ok", delay=0.1), _ok("ok", delay=0.3))

    async def go() -> list[str]:
        svc.memory_ready()
        svc.start()
        seen = []
        for _ in range(60):
            seen.append(_stage(svc, "eva")["detail"])
            if svc.status()["done"]:
                break
            await asyncio.sleep(0.01)
        return seen

    seen = asyncio.run(go())
    assert "モデルを GPU に読み込み中" in seen
    assert "声を準備中" in seen
    assert _stage(svc, "eva")["state"] == "ok"


def test_ollama_missing_is_skipped_not_failed(tmp_path):
    # Ollama が無いときは待たずに「飛ばした」。起動画面はそのまま開いてよい
    svc = _service(tmp_path, _ok("unreachable"), _ok("off"))
    _run_until_done(svc)
    eva = _stage(svc, "eva")
    assert eva["state"] == "skipped"
    assert "Ollama" in eva["detail"]
    assert svc.status()["done"] is True


def test_unexpected_error_becomes_failed(tmp_path):
    async def boom() -> str:
        raise RuntimeError("思わぬ失敗")

    svc = _service(tmp_path, boom, _ok("ok"))
    _run_until_done(svc)
    assert _stage(svc, "eva")["state"] == "failed"
    assert svc.status()["done"] is True


def test_voice_failure_does_not_fail_eva(tmp_path):
    # 声が使えなくても会話はできるので、段階は LLM の結果で決める
    svc = _service(tmp_path, _ok("ok"), _ok("failed"))
    _run_until_done(svc)
    assert _stage(svc, "eva")["state"] == "ok"


def test_warmup_off_skips_without_calling(tmp_path):
    called = []

    async def llm() -> str:
        called.append(1)
        return "ok"

    svc = _service(tmp_path, llm, _ok("ok"))
    svc.set_warmup(False)  # 歯車で切った(config より優先)
    _run_until_done(svc)
    assert called == []
    assert _stage(svc, "eva")["state"] == "skipped"
    assert svc.settings_json() == {"warmup": False}


def test_saved_setting_wins_over_config(tmp_path):
    store = Store(tmp_path / "s.db")
    store.set_state(WARMUP_KEY, "1")
    svc = StartupService(store, StartupConfig(warmup=False), _ok("ok"), _ok("ok"))
    assert svc.warmup_enabled is True


def test_aclose_cancels_running_warm_up(tmp_path):
    # 閉じるときは先読みを待たない(遅い読み込みの途中でもすぐ閉じられる)
    svc = _service(tmp_path, _ok("ok", delay=30), _ok("ok", delay=30))

    async def go() -> float:
        svc.start()
        await asyncio.sleep(0.01)
        began = time.monotonic()
        await svc.aclose()
        return time.monotonic() - began

    assert asyncio.run(go()) < 1.0


# --- LLM クライアントの先読み ---


def _client(handler) -> OpenAICompatClient:
    c = OpenAICompatClient("http://llm.test/v1", "eva")
    c._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return c


def test_llm_warm_up_sends_one_token_request():
    got = []

    def handler(req: httpx.Request) -> httpx.Response:
        got.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "は"}}]})

    c = _client(handler)
    msgs = [{"role": "system", "content": "人格"}, {"role": "user", "content": "。"}]
    assert asyncio.run(c.warm_up(msgs)) == "ok"
    body = got[0]
    # 会話と同じ口・同じモデル。1文字だけ書かせ、keep_alive などは会話と同じく送らない
    assert body["model"] == "eva"
    assert body["max_tokens"] == 1
    assert body["stream"] is False
    assert body["messages"] == msgs
    assert "keep_alive" not in body and "options" not in body


def test_llm_warm_up_reports_unreachable_and_errors():
    def down(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("つながらない")

    def error(req: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model not found"})

    assert asyncio.run(_client(down).warm_up([])) == "unreachable"
    assert asyncio.run(_client(error).warm_up([])) == "failed"


def test_llm_warm_up_retries_without_reasoning_flag():
    got = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        got.append(body)
        if "reasoning_effort" in body:
            return httpx.Response(400)  # 思考オフの指定を知らない古いサーバー
        return httpx.Response(200, json={})

    assert asyncio.run(_client(handler).warm_up([])) == "ok"
    assert len(got) == 2 and "reasoning_effort" not in got[1]


# --- 窓口(コア全体を組み立てて) ---


class WarmLLM:
    """先読みに対応した偽の LLM。送られた文を覚えておく。"""

    def __init__(self) -> None:
        self.warmed: list[tuple[list[dict[str, str]], str | None]] = []

    async def stream_chat(self, messages, *, model=None) -> AsyncIterator[str]:
        yield "こんにちは"

    async def is_reachable(self) -> bool:
        return True

    async def warm_up(self, messages, *, model=None) -> str:
        self.warmed.append((messages, model))
        return "ok"


def _wait_done(c: TestClient) -> dict:
    for _ in range(100):
        st = c.get("/v1/system/startup", headers=H).json()
        if st["done"]:
            return st
        time.sleep(0.02)
    raise AssertionError("起動の段階が終わりません")


def test_startup_endpoint_reports_warm_up(tmp_path):
    llm = WarmLLM()
    app = create_app(Settings.load(data_dir=tmp_path), token=TOKEN, dev=True, llm=llm)
    with TestClient(app) as c:
        assert c.get("/v1/system/startup").status_code == 401  # ほかの窓口と同じくトークンで守る
        st = _wait_done(c)
        assert [s["state"] for s in st["stages"]] == ["ok", "ok", "ok"]
        assert st["warmup"] is True
    # キャラなし(汎用)でも土台の人格の文を system に入れて先読みする
    messages, model = llm.warmed[0]
    assert messages[0]["role"] == "system" and "SENTINEL" in messages[0]["content"]
    assert messages[-1]["role"] == "user"
    assert model == "qwen2.5:7b-instruct"


def test_startup_settings_patch(tmp_path):
    llm = WarmLLM()
    app = create_app(Settings.load(data_dir=tmp_path), token=TOKEN, dev=True, llm=llm)
    with TestClient(app) as c:
        r = c.patch("/v1/system/startup/settings", headers=H, json={"warmup": False})
        assert r.status_code == 200 and r.json() == {"warmup": False}
        assert c.get("/v1/system/startup/settings", headers=H).json() == {"warmup": False}
        assert c.patch("/v1/system/startup/settings", headers=H, json={}).status_code == 422
    # 次の起動では先読みしない
    llm2 = WarmLLM()
    app2 = create_app(Settings.load(data_dir=tmp_path), token=TOKEN, dev=True, llm=llm2)
    with TestClient(app2) as c:
        st = _wait_done(c)
        assert st["stages"][2]["state"] == "skipped"
    assert llm2.warmed == []


def test_llm_without_warm_up_is_skipped(tmp_path):
    # 先読みを持たない LLM(古い偽物など)でも、起動の段階は終わる
    class PlainLLM:
        async def stream_chat(self, messages, *, model=None) -> AsyncIterator[str]:
            yield "やあ"

        async def is_reachable(self) -> bool:
            return True

    app = create_app(Settings.load(data_dir=tmp_path), token=TOKEN, dev=True, llm=PlainLLM())
    with TestClient(app) as c:
        st = _wait_done(c)
        assert st["stages"][2]["state"] == "skipped"
