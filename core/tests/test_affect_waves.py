"""疑似感情 PR3 のテスト:脳波モード(waves.py)・気分(engine.mood)・声のスタイル・気分の知らせ係。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from sentinel_core.emotion import body, waves
from sentinel_core.emotion.engine import AffectEngine
from sentinel_core.emotion.ticker import MoodTicker
from sentinel_core.events import EventHub
from sentinel_core.memory.store import Store
from sentinel_core.tts.service import pick_speaker

JST = timezone(timedelta(hours=9))


def _params() -> body.BodyParams:
    p = body.params_from({})
    return body.BodyParams(**{**p.__dict__, "tz": JST})


def _at(hh: int, mm: int = 0) -> datetime:
    return datetime(2026, 12, 1, hh, mm, tzinfo=JST)


def _lv(now: datetime, **over: float) -> dict[str, float]:
    lv = body.levels(body.BodyState(), now, _params())
    return {**lv, **over}


# --- 脳波モード(waves.py) ---


def test_bands_sum_to_one_and_talking_is_beta():
    now = _at(14)
    w = waves.compute(_lv(now, sleep_pressure=0.4), _params(), now, idle_min=0)
    assert sum(w.bands.values()) == pytest.approx(1.0)
    assert w.dominant == "beta"


def test_daytime_idle_is_alpha_evening_idle_is_theta_night_is_delta():
    p = _params()
    noon = _at(14)
    assert waves.compute(_lv(noon, sleep_pressure=0.4), p, noon, 30).dominant == "alpha"
    late = _at(23)
    lv = _lv(late, sleep_pressure=0.8)
    assert lv["melatonin"] > 0.1  # 就寝の前からメラトニンが上がり始めている
    assert waves.compute(lv, p, late, 20).dominant == "theta"
    night = _at(2)
    assert waves.compute(_lv(night, sleep_pressure=0.8), p, night, 120).dominant == "delta"


def test_excitement_is_gamma_and_speeds_up_speech():
    now = _at(14)
    calm = waves.compute(_lv(now, sleep_pressure=0.3), _params(), now, 0)
    hyped = waves.compute(
        _lv(now, sleep_pressure=0.3, dopamine=0.85, noradrenaline=0.6), _params(), now, 0
    )
    assert hyped.dominant == "gamma"
    assert hyped.speed > calm.speed
    assert 0.95 <= hyped.speed <= 1.05


def test_drowsy_speaks_slower_within_five_percent():
    late = _at(23)
    w = waves.compute(_lv(late, sleep_pressure=0.9), _params(), late, 25)
    assert 0.95 <= w.speed < 1.0


# --- 気分(engine.mood) ---


class Clock:
    def __init__(self, t: datetime) -> None:
        self.t = t

    def __call__(self) -> datetime:
        return self.t


def _engine(tmp_path: Path, clock: Clock) -> AffectEngine:
    store = Store(tmp_path / "s.db")
    return AffectEngine(store.path, lambda cid: _params() if cid == "eva" else None, clock=clock)


def test_mood_follows_feelings_and_time(tmp_path: Path):
    clock = Clock(_at(13))
    eng = _engine(tmp_path, clock)
    assert eng.mood(None) is None
    eng.on_turn("eva", "こんにちは")
    m = eng.mood("eva")
    assert m is not None
    assert m["waves"]["dominant"] == "beta" and m["avatar"] is None
    assert m["whisper"] is False and m["bias_face"] is None
    # 強い寂しさ → 待機中の顔も文の寄せ先も「悲しみ」
    eng.feel("eva", "loneliness", 0.8)
    m = eng.mood("eva")
    assert m is not None
    assert m["bias_face"] == "sorrow" and m["idle_face"] == "sorrow"
    assert 0 < m["idle_face_strength"] <= 0.5


def test_mood_at_night_whispers_and_sleeps(tmp_path: Path):
    clock = Clock(_at(8))
    eng = _engine(tmp_path, clock)
    while clock.t < _at(23, 30):  # 朝から夜まで、ときどき話す(睡眠圧がたまる)
        eng.on_turn("eva", None)
        clock.t += timedelta(minutes=50)
    clock.t = _at(23, 50)  # 夜更けにうとうとしている(θ)→ ささやき
    m = eng.mood("eva")
    assert m is not None and m["whisper"] is True and m["avatar"] == "drowsy"
    clock.t = _at(23, 30) + timedelta(hours=3)  # 夜中に 3時間無操作
    m = eng.mood("eva")
    assert m is not None and m["avatar"] == "sleeping"


# --- 声のスタイル ---

STYLES = {"normal": 122, "sorrow": 124, "whisper": 125}


def test_pick_speaker():
    assert pick_speaker(122, STYLES, "sorrow", False) == 124
    assert pick_speaker(122, STYLES, "sorrow", True) == 124  # 悲しみはささやきより優先
    assert pick_speaker(122, STYLES, "joy", True) == 125
    assert pick_speaker(122, STYLES, "joy", False) == 122
    assert pick_speaker(122, STYLES, "angry", False) == 122  # 怒りは書かなければ使わない
    assert pick_speaker(3, STYLES, "sorrow", True) == 3  # 別の声を選んでいるときは切り替えない
    assert pick_speaker(None, STYLES, "sorrow", True) is None
    assert pick_speaker(122, {}, "sorrow", True) == 122


# --- 気分の知らせ係 ---


class FakeOrganizer:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.running = False

    async def run(self, trigger: str = "manual") -> dict[str, Any]:
        self.calls.append(trigger)
        return {"status": "done"}


def test_ticker_publishes_mood_and_organizes_while_resting(tmp_path: Path):
    async def scenario() -> None:
        clock = Clock(_at(23, 30))
        eng = _engine(tmp_path, clock)
        eng.on_turn("eva", "おやすみ")
        hub = EventHub()
        q = hub.subscribe()
        org = FakeOrganizer()
        ticker = MoodTicker(eng, hub, lambda: "eva", organizer=org, interval_seconds=0.01)
        # 話した直後:知らせるが、整理はしない
        ticker.start()
        ev = await asyncio.wait_for(q.get(), 1)
        assert ev is not None and ev["type"] == "mood" and ev["character_id"] == "eva"
        assert org.calls == []
        # 夜中に長く黙っている → 眠り(δ)→ 整理を1回動かす
        clock.t += timedelta(hours=2)
        for _ in range(20):
            await asyncio.sleep(0.02)
            if org.calls:
                break
        await ticker.aclose()
        assert org.calls and set(org.calls) == {"rest"}

    asyncio.run(scenario())


def test_ticker_does_nothing_in_generic_mode(tmp_path: Path):
    async def scenario() -> None:
        eng = _engine(tmp_path, Clock(_at(12)))
        ticker = MoodTicker(eng, EventHub(), lambda: None, interval_seconds=0)
        ticker.start()  # 間隔 0 なら回らない
        assert await ticker.publish() is None
        await ticker.aclose()

    asyncio.run(scenario())
