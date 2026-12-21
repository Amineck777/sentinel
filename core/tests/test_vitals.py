"""PC の様子(ADR 0128 PR3)のテスト。本物の GPU・Ollama は使わない。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.settings import Settings
from sentinel_core.vitals import GpuReader, VitalsConfig, VitalsService, reply_speed

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}


class FakeGpu(GpuReader):
    """決まった値を返す GPU。読めた回数を数える(作り直しの回数を確かめるため)。"""

    def __init__(self, value: tuple[dict[str, Any], dict[str, Any]] | None) -> None:
        super().__init__(enabled=False)
        self.value = value
        self.reads = 0
        self.note = None if value else "no_gpu"

    def read(self) -> tuple[dict[str, Any], dict[str, Any]] | None:
        self.reads += 1
        return self.value


def _row(first: int, start: int, done: int, tokens: int, error: str | None = None) -> dict:
    return {
        "completion_tokens": tokens,
        "error": error,
        "timings": {"marks": {"first_token": first, "llm_first": start, "llm_done": done}},
    }


def test_reply_speed_uses_median_and_skips_errors() -> None:
    rows = [
        _row(1000, 900, 1900, 30),  # 30 tok/s
        _row(1200, 1100, 2100, 40),  # 40 tok/s
        _row(15000, 14000, 15000, 20),  # 読み込み直しの1回(遅い)。中央値なら引っぱられない
        _row(500, 400, 900, 999, error="boom"),  # エラーは数えない
    ]
    sp = reply_speed(rows)
    assert sp == {"first_char_sec": 1.2, "tokens_per_sec": 30.0, "turns": 3}


def test_reply_speed_none_without_data() -> None:
    assert reply_speed([]) is None
    assert reply_speed([{"timings": {"marks": {}}, "completion_tokens": None}]) is None


def test_snapshot_reads_everything_and_caches() -> None:
    gpu = FakeGpu(
        (
            {"percent": 42.0, "name": "RTX", "temp_c": 55},
            {"percent": 75.0, "used_gb": 6.0, "total_gb": 8.0},
        )
    )
    now = [100.0]

    async def model_status(name: str) -> dict[str, Any] | None:
        assert name == "eva"
        return {"loaded": True, "gpu_percent": 88}

    svc = VitalsService(
        VitalsConfig(warn_percent=70, min_interval_sec=1.0),
        model_status=model_status,
        active_model=lambda: "eva",
        recent_timings=lambda n: [_row(1000, 900, 1900, 30)],
        gpu=gpu,
        clock=lambda: now[0],
    )

    async def run() -> None:
        a = await svc.snapshot()
        assert a["gpu"]["percent"] == 42.0 and a["vram"]["total_gb"] == 8.0
        assert a["gpu_note"] is None
        assert a["model"] == {"name": "eva", "loaded": True, "gpu_percent": 88}
        assert a["speed"]["tokens_per_sec"] == 30.0
        assert a["warn_percent"] == 70
        assert 0 <= a["cpu"]["percent"] <= 100 and a["ram"]["total_gb"] > 0
        # 1秒以内にもう一度聞かれても作り直さない(窓が2つ見に来ても重くならない)
        now[0] += 0.5
        await svc.snapshot()
        assert gpu.reads == 1
        now[0] += 1.0
        await svc.snapshot()
        assert gpu.reads == 2

    asyncio.run(run())


def test_snapshot_without_gpu_or_ollama() -> None:
    async def model_status(name: str) -> dict[str, Any] | None:
        return None  # Ollama 以外・時間切れ

    svc = VitalsService(
        VitalsConfig(), model_status=model_status, active_model=lambda: "eva", gpu=FakeGpu(None)
    )
    snap = asyncio.run(svc.snapshot())
    assert snap["gpu"] is None and snap["vram"] is None
    assert snap["gpu_note"] == "no_gpu"
    assert snap["model"] is None and snap["speed"] is None


def test_gpu_reader_off() -> None:
    reader = GpuReader(enabled=False)
    assert reader.read() is None and reader.note == "off"


def test_config_from_dict_clamps() -> None:
    cfg = VitalsConfig.from_dict({"poll_sec": 0.1, "speed_turns": 0, "gpu": False})
    assert cfg.poll_sec == 0.5 and cfg.speed_turns == 1 and cfg.gpu is False


def test_endpoint(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    settings.data["vitals"] = {**settings.data["vitals"], "gpu": False}
    app = create_app(settings=settings, token=TOKEN)
    with TestClient(app) as c:
        r = c.get("/v1/system/vitals", headers=H)
        assert r.status_code == 200
        body = r.json()
        assert body["gpu_note"] == "off" and body["poll_sec"] == 2
        assert body["ram"]["total_gb"] > 0
        assert c.get("/v1/system/vitals").status_code in (401, 403)  # 合言葉が要る
