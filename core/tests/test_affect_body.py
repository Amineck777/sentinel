"""疑似感情の体の層(ADR 0118 の PR1)。

- 半減期で基準点へ戻る / 性格の効きやすさ / 1日のリズム(メラトニン・朝のコルチゾール)
- 睡眠圧:昼は起きて待ち、夜に会話が途切れたら眠る
- 基準点にいるときの PAD は性格の気質そのもの
- Pack の affect: 欄(書き間違いは不正 Pack)/ 保存して読み直せる / 確認用 API / シミュレーター
"""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.character.pack import load_pack
from sentinel_core.emotion import body
from sentinel_core.emotion.engine import AffectEngine
from sentinel_core.memory.store import Store
from sentinel_core.settings import Settings

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}
JST = timezone(timedelta(hours=9))


def _params(**affect: object) -> body.BodyParams:
    p = body.params_from(affect)
    return body.BodyParams(**{**p.__dict__, "tz": JST})  # リズムの時刻を日本時間で固定する


def _at(day: int, hh: int, mm: int = 0) -> datetime:
    return datetime(2026, 12, 1 + day, hh, mm, tzinfo=JST)


# --- 計算(body.py) ---


def test_pulse_halves_at_half_life_and_returns_to_set_point():
    p = _params()
    t0 = _at(0, 12)
    state = body.BodyState(pulses=[body.make_pulse("dopamine", 0.4, t0, p)])
    sp = p.specs["dopamine"].set_point
    assert body.levels(state, t0, p)["dopamine"] == pytest.approx(sp + 0.4)
    assert body.levels(state, t0 + timedelta(minutes=30), p)["dopamine"] == pytest.approx(sp + 0.2)
    assert body.levels(state, t0 + timedelta(hours=6), p)["dopamine"] == pytest.approx(sp, abs=1e-3)


def test_reactivity_scales_pulse():
    calm = _params(reactivity={"cortisol": 0.5})
    x = body.make_pulse("cortisol", 0.4, _at(0, 12), calm)
    assert x.amount == pytest.approx(0.2)  # 動じにくい性格は、同じ出来事でも上がり方が半分


def test_rhythmic_hormones_cannot_be_pulsed():
    with pytest.raises(ValueError):
        body.make_pulse("melatonin", 0.3, _at(0, 12), _params())


def test_melatonin_high_at_night_low_at_noon_and_cortisol_morning_peak():
    p = _params()
    empty = body.BodyState()
    night = body.levels(empty, _at(1, 3), p)
    noon = body.levels(empty, _at(1, 12), p)
    morning = body.levels(empty, _at(1, 7, 30), p)
    assert night["melatonin"] > 0.6 > noon["melatonin"] == pytest.approx(p.melatonin_base)
    assert morning["cortisol"] > noon["cortisol"] + 0.1  # 起きて30分後ごろの山


def test_sleep_pressure_rises_in_day_even_if_idle_and_falls_after_night_sleep():
    p = _params()
    morning = body.SleepState(pressure=0.2, at=_at(0, 8))
    # 昼は会話が空いても眠らない(起きて待っている)ので、たまり続ける
    afternoon = body.sleep_pressure_at(morning, _at(0, 15), p)
    assert afternoon > 0.2
    # 夜 23 時まで話して、そのまま朝まで話さなければ眠る → 朝には下がっている
    late = body.SleepState(pressure=0.7, at=_at(0, 23))
    assert body.sleep_pressure_at(late, _at(1, 7), p) < 0.3
    # 夜でも、途切れてすぐ(sleep_gap 未満)はまだ起きている
    assert body.sleep_pressure_at(late, _at(0, 23, 30), p) > 0.7


def test_late_night_leaves_more_tiredness_next_morning():
    p = _params()
    early = body.SleepState(pressure=0.6, at=_at(0, 23))
    late = body.SleepState(pressure=0.75, at=_at(1, 2))  # 夜更かし(2時まで)
    assert body.sleep_pressure_at(late, _at(1, 8), p) > body.sleep_pressure_at(early, _at(1, 8), p)


def test_pad_at_rest_is_temperament():
    p = _params(temperament={"P": 0.2, "A": -0.2, "D": 0.1})
    state = body.BodyState(sleep=body.SleepState(pressure=0.2, at=_at(0, 14)))
    pad = body.body_pad(body.levels(state, _at(0, 14), p), p)
    assert pad == pytest.approx((0.2, -0.2, 0.1), abs=1e-6)


def test_stress_lowers_pleasure_and_raises_arousal():
    p = _params()
    t = _at(0, 14)
    rest = body.BodyState(sleep=body.SleepState(pressure=0.2, at=t))
    stressed = body.BodyState(pulses=[body.make_pulse("cortisol", 0.4, t, p)], sleep=rest.sleep)
    calm = body.body_pad(body.levels(rest, t, p), p)
    tense = body.body_pad(body.levels(stressed, t, p), p)
    assert tense[0] < calm[0] and tense[1] > calm[1] and tense[2] < calm[2]


def test_old_spent_pulses_are_dropped_but_recent_ones_kept():
    p = _params()
    t = _at(0, 12)
    old = body.make_pulse("noradrenaline", 0.3, t - timedelta(days=3), p, id="old")
    recent = body.make_pulse("noradrenaline", 0.3, t - timedelta(hours=5), p, id="recent")
    kept = body.active_pulses([old, recent], t)
    assert [x.id for x in kept] == ["recent"]  # 効き終わっていても 48 時間以内は線を描くため残す


@pytest.mark.parametrize(
    "affect",
    [
        {"set_points": {"adrenaline": 0.5}},  # 知らない名前
        {"set_points": {"serotonin": 1.5}},  # 範囲外
        {"half_lives": {"cortisol": 0}},
        {"temperament": {"P": 2}},
    ],
)
def test_bad_affect_is_rejected(affect: dict):
    with pytest.raises(ValueError):
        body.params_from(affect)


def test_parse_clock():
    assert body.parse_clock("07:30") == 450
    assert body.parse_clock("24:00") == 1440
    with pytest.raises(ValueError):
        body.parse_clock("25:00")


# --- Pack ---


def _write_pack(root: Path, cid: str, extra: str = "") -> Path:
    pack = root / "characters" / cid
    (pack / "persona").mkdir(parents=True)
    (pack / "character.yaml").write_text(
        f"schema_version: 1\nid: {cid}\ndisplay_name: {cid}\n{extra}", encoding="utf-8"
    )
    (pack / "persona" / "persona.md").write_text("テスト人格。", encoding="utf-8")
    return pack


def test_pack_reads_affect_and_rejects_typos(tmp_path: Path):
    good = load_pack(_write_pack(tmp_path, "eva", "affect:\n  set_points:\n    serotonin: 0.65\n"))
    assert good.valid and good.affect == {"set_points": {"serotonin": 0.65}}
    bad = load_pack(_write_pack(tmp_path, "bad", "affect:\n  set_points:\n    seratonin: 0.6\n"))
    assert not bad.valid and "seratonin" in (bad.error or "")
    plain = load_pack(_write_pack(tmp_path, "plain"))
    assert plain.valid and plain.affect == {}  # 書かなければ標準の値


# --- 保存(engine.py) ---


class Clock:
    def __init__(self, t: datetime) -> None:
        self.t = t

    def __call__(self) -> datetime:
        return self.t


def _engine(tmp_path: Path, clock: Clock) -> AffectEngine:
    store = Store(tmp_path / "s.db")
    return AffectEngine(
        store.path,
        lambda cid: _params() if cid == "eva" else None,
        clock=clock,
    )


def test_engine_persists_pulses_and_sleep(tmp_path: Path):
    clock = Clock(_at(0, 10).astimezone(UTC))
    eng = _engine(tmp_path, clock)
    eng.on_activity("eva")
    row = eng.pulse("eva", "oxytocin", 0.3, source="test")
    assert row is not None and row["amount"] == pytest.approx(0.3)
    snap = eng.snapshot("eva")
    assert snap is not None
    assert snap["hormones"]["oxytocin"]["value"] == pytest.approx(0.7, abs=1e-3)
    assert snap["last_active_at"] is not None
    # 2時間後(半減期 = 2時間)には半分
    clock.t += timedelta(hours=2)
    snap = _engine(tmp_path, clock).snapshot("eva")  # 作り直しても DB から読み直せる
    assert snap is not None
    assert snap["hormones"]["oxytocin"]["value"] == pytest.approx(0.55, abs=1e-3)


def test_engine_ignores_generic_mode_and_unknown_pack(tmp_path: Path):
    eng = _engine(tmp_path, Clock(_at(0, 10)))
    eng.on_activity(None)
    assert eng.snapshot(None) is None
    assert eng.snapshot("nobody") is None
    assert eng.pulse("nobody", "dopamine", 0.1, source="t") is None


def test_engine_prunes_spent_pulses(tmp_path: Path):
    clock = Clock(_at(0, 10))
    eng = _engine(tmp_path, clock)
    eng.pulse("eva", "noradrenaline", 0.3, source="test")
    clock.t += timedelta(days=3)
    eng.on_activity("eva")
    with sqlite3.connect(tmp_path / "s.db") as c:
        assert c.execute("SELECT count(*) FROM affect_pulses").fetchone()[0] == 0


def test_disabled_engine_does_nothing(tmp_path: Path):
    store = Store(tmp_path / "s.db")
    eng = AffectEngine(store.path, lambda cid: _params(), enabled=False)
    assert eng.snapshot("eva") is None


# --- API とチャット ---


def test_api_and_chat_touch(tmp_path: Path):
    _write_pack(tmp_path, "eva")
    (tmp_path / "config.yaml").write_text("character:\n  active: eva\n", encoding="utf-8")
    app = create_app(Settings.load(data_dir=tmp_path), token=TOKEN, dev=True)
    with TestClient(app) as c:
        snap = c.get("/v1/affect", headers=H).json()
        assert snap["character_id"] == "eva" and set(snap["hormones"]) == set(body.HORMONES)
        assert snap["last_active_at"] is None
        r = c.post("/v1/affect/pulse", headers=H, json={"hormone": "dopamine", "amount": 0.2})
        assert r.status_code == 200
        assert r.json()["affect"]["hormones"]["dopamine"]["value"] > 0.6
        assert (
            c.post(
                "/v1/affect/pulse", headers=H, json={"hormone": "melatonin", "amount": 0.2}
            ).status_code
            == 422
        )
        assert (
            c.post(
                "/v1/affect/pulse", headers=H, json={"hormone": "dopamine", "amount": 2}
            ).status_code
            == 422
        )
        # 話しかけると「起きている」記録が付く(返答の生成は待たない)
        c.post("/v1/chat", headers=H, json={"content": "おはよう"})
        assert c.get("/v1/affect", headers=H).json()["last_active_at"] is not None


def test_api_in_generic_mode(tmp_path: Path):
    app = create_app(Settings.load(data_dir=tmp_path), token=TOKEN, dev=True)
    with TestClient(app) as c:
        assert c.get("/v1/affect", headers=H).status_code == 409


# --- シミュレーター ---


def _load_sim():
    path = Path(__file__).resolve().parents[2] / "scripts" / "affect_sim.py"
    spec = importlib.util.spec_from_file_location("affect_sim", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["affect_sim"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_simulator_runs_builtin_scenario():
    sim = _load_sim()
    rows = sim.simulate(sim.BUILTIN, body.params_from({}))
    assert len(rows) == 48 * 6 + 1  # 48時間を10分刻み(両端を含む)
    assert {"time", "P", "A", "D", "feelings", *body.HORMONES} <= set(rows[0])
    # 昼に褒められた:誇りが生まれ、誇りが出したドーパミンで小さな山ができる
    assert max(r["dopamine"] for r in rows) > 0.53
    assert any("誇り" in r["feelings"] for r in rows)
