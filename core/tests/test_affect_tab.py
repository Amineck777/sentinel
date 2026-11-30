"""疑似感情 PR6 のテスト:記憶の窓の「気持ち」タブが使うもの(ADR 0118 §8、学習ノート 19)。

- 線: ホルモンの24時間の線(保存したパルスから計算し直す)
- 取り消し・元に戻す: 気持ち1件(出したホルモンごと)、関係の変化1件(後の値も計算し直す)
- 初期化: 今の気持ち・関係を初期値へ。履歴は消さない
- API と、グラフの節目の色に使う出来事の種類
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.emotion import body, relationship
from sentinel_core.emotion.engine import AffectEngine
from sentinel_core.emotion.judge import BreakAffect, BreakEmotion
from sentinel_core.memory.graph import MemoryGraph
from sentinel_core.memory.store import Store
from sentinel_core.settings import Settings

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}
JST = timezone(timedelta(hours=9))


def _params() -> body.BodyParams:
    p = body.params_from({})
    return body.BodyParams(**{**p.__dict__, "tz": JST})


def _at(day: int, hh: int, mm: int = 0) -> datetime:
    return datetime(2026, 12, 1, hh, mm, tzinfo=JST) + timedelta(days=day)


class Clock:
    def __init__(self, t: datetime) -> None:
        self.t = t

    def __call__(self) -> datetime:
        return self.t


def _engine(tmp_path: Path, clock: Clock) -> AffectEngine:
    store = Store(tmp_path / "s.db")
    return AffectEngine(store.path, lambda cid: _params() if cid == "eva" else None, clock=clock)


def _rows(tmp_path: Path, sql: str) -> list[tuple]:
    with sqlite3.connect(tmp_path / "s.db") as c:
        return c.execute(sql).fetchall()


def test_history_curves_follow_saved_pulses(tmp_path: Path):
    clock = Clock(_at(0, 12))
    eng = _engine(tmp_path, clock)
    eng.on_turn("eva", "こんにちは")  # 最後に話した時刻(睡眠圧の線はここから)
    eng.feel("eva", "joy", 0.8, target="マスター", reason="褒めてくれた")
    clock.t += timedelta(hours=1)
    h = eng.history("eva")
    assert h is not None and eng.history(None) is None and eng.history("nobody") is None
    curves = h["curves"]
    n = 24 * 60 // curves["step_min"] + 1
    assert len(curves["at"]) == n and all(len(v) == n for v in curves["hormones"].values())
    dop = curves["hormones"]["dopamine"]
    sp = curves["set_points"]["dopamine"]
    # 喜ぶ前(2時間前より昔)は基準点、喜んだ直後に上がり、今は戻りかけ
    assert dop[0] == pytest.approx(sp, abs=1e-3)
    peak = max(x for x in dop if x is not None)
    assert peak > sp + 0.05 and sp < dop[-1] < peak
    # 睡眠圧は最後に話した時刻より前が分からない(None)
    sleep = curves["hormones"]["sleep_pressure"]
    assert sleep[0] is None and sleep[-1] is not None
    assert h["feelings"][0]["kind"] == "joy" and h["feelings"][0]["status"] == "active"
    assert 0 < h["feelings"][0]["now"] < h["feelings"][0]["intensity"]


def test_undo_feeling_cancels_its_hormones_and_can_be_redone(tmp_path: Path):
    clock = Clock(_at(0, 12))
    eng = _engine(tmp_path, clock)
    fid = eng.feel("eva", "joy", 0.9, target="マスター")["id"]  # type: ignore[index]
    before = eng.snapshot("eva")
    assert before is not None
    joy_dop = before["hormones"]["dopamine"]["value"]

    done = eng.undo("eva", "feeling", fid)
    assert done["status"] == "undone"
    snap = eng.snapshot("eva")
    assert snap is not None and not snap["feelings"]
    assert snap["hormones"]["dopamine"]["value"] < joy_dop  # 出したホルモンも打ち消した
    assert {r[0] for r in _rows(tmp_path, "SELECT status FROM affect_pulses")} == {"undone"}
    # 取り消したことも履歴に残る(行は消さない)
    h = eng.history("eva")
    assert h is not None and h["feelings"][0]["status"] == "undone"
    assert h["feelings"][0]["now"] == 0.0
    # 2回は取り消せない。元に戻すと、気持ちもホルモンも戻る
    with pytest.raises(LookupError):
        eng.undo("eva", "feeling", fid)
    eng.redo("eva", "feeling", fid)
    again = eng.snapshot("eva")
    assert again is not None and again["feelings"][0]["kind"] == "joy"
    assert again["hormones"]["dopamine"]["value"] == pytest.approx(joy_dop)
    with pytest.raises(LookupError):
        eng.redo("eva", "feeling", fid)
    with pytest.raises(ValueError):
        eng.undo("eva", "hormone", fid)


def test_undo_relation_change_replays_later_values(tmp_path: Path):
    clock = Clock(_at(0, 12))
    eng = _engine(tmp_path, clock)
    first = eng.on_break("eva", BreakAffect(trust=0.05, closeness=0.03, reason="任せてくれた"))
    clock.t += timedelta(hours=1)
    eng.on_break("eva", BreakAffect(trust=0.02, reason="約束を守ってくれた"))
    assert first is not None
    rel = eng.relationship("eva")
    assert rel["trust"] == pytest.approx(0.57) and rel["closeness"] == pytest.approx(0.33)

    eng.undo("eva", "relation", first["relationship"]["id"])
    rel = eng.relationship("eva")
    # 1件目を取り消すと、2件目の「変化後の値」も初期値から足し直される
    assert rel["trust"] == pytest.approx(0.52) and rel["closeness"] == pytest.approx(0.3)
    assert rel["history"][0]["trust"] == pytest.approx(0.52)
    # 取り消した分は1日の上限にも数えない(もう +0.08 まで上がれる)
    eng.on_break("eva", BreakAffect(trust=0.05, reason="また任せてくれた"))
    assert eng.relationship("eva")["trust"] == pytest.approx(0.57)

    eng.redo("eva", "relation", first["relationship"]["id"])
    assert eng.relationship("eva")["trust"] == pytest.approx(0.62)


def test_reset_returns_to_initial_but_keeps_history(tmp_path: Path):
    clock = Clock(_at(0, 12))
    eng = _engine(tmp_path, clock)
    eng.on_turn("eva", "ありがとう")
    eng.on_break(
        "eva",
        BreakAffect(
            emotions=[BreakEmotion("joy", 0.7, "マスター", "褒めてくれた")],
            closeness=0.05,
            reason="打ち解けた",
        ),
        message_id="m1",
    )
    undone = eng.feel("eva", "sadness", 0.4)
    assert undone is not None
    eng.undo("eva", "feeling", undone["id"])

    done = eng.reset("eva")
    assert done["feelings"] >= 3 and done["relationship_events"] >= 1
    snap = eng.snapshot("eva")
    assert snap is not None and not snap["feelings"]
    assert snap["relationship"]["closeness"] == relationship.CLOSENESS_INIT
    assert snap["relationship"]["trust"] == relationship.TRUST_INIT
    assert snap["hormones"]["dopamine"]["value"] == pytest.approx(
        snap["hormones"]["dopamine"]["set_point"]
    )
    h = eng.history("eva")
    assert h is not None
    # 履歴は残る。初期化したものは戻せない(取り消したものも、初期化で戻せなくなる)
    assert {f["status"] for f in h["feelings"]} == {"reset"}
    with pytest.raises(LookupError):
        eng.redo("eva", "feeling", undone["id"])
    events = h["relationship"]["events"]
    assert events[0]["source"] == "reset" and events[0]["status"] == "active"
    with pytest.raises(LookupError):
        eng.undo("eva", "relation", events[0]["id"])
    # 初期化の後も、同じ会話をもう一度判定して二重に動かすことはない
    assert eng.on_break("eva", BreakAffect(closeness=0.05, reason="x"), message_id="m1") is None


def test_undone_rows_are_pruned_after_48_hours(tmp_path: Path):
    clock = Clock(_at(0, 12))
    eng = _engine(tmp_path, clock)
    fid = eng.feel("eva", "joy", 0.5)["id"]  # type: ignore[index]
    eng.undo("eva", "feeling", fid)
    clock.t += timedelta(hours=49)
    eng.on_turn("eva", "おはよう")
    left = _rows(tmp_path, f"SELECT count(*) FROM affect_feelings WHERE id = '{fid}'")
    assert left == [(0,)]
    assert _rows(tmp_path, "SELECT count(*) FROM affect_pulses WHERE status = 'undone'") == [(0,)]


def test_graph_nodes_carry_episode_kind(tmp_path: Path):
    store = Store(tmp_path / "s.db")
    with sqlite3.connect(store.path) as c:
        c.execute(
            "INSERT INTO episodes(id, session_id, started_at, ended_at, summary, importance, "
            "created_at, kind) VALUES ('ep1', 's1', '2026-12-01T00:00:00Z', "
            "'2026-12-01T01:00:00Z', '初めて相談された', "
            "0.6, '2026-12-01T01:00:00Z', 'milestone')"
        )
        c.execute(
            "INSERT INTO mem_nodes(id, kind, label, origin, confidence, importance, status, "
            "created_at, updated_at) VALUES ('ep1', 'episode', '初めて相談された', 'extracted', "
            "1, 0.6, 'active', '2026-12-01T01:00:00Z', '2026-12-01T01:00:00Z')"
        )
    nodes = MemoryGraph(store.path).graph()["nodes"]
    assert [(n["id"], n["episode_kind"]) for n in nodes] == [("ep1", "milestone")]


# --- API ---


def _write_pack(root: Path, cid: str) -> None:
    pack = root / "characters" / cid
    (pack / "persona").mkdir(parents=True)
    (pack / "character.yaml").write_text(
        f"schema_version: 1\nid: {cid}\ndisplay_name: エヴァ\n", encoding="utf-8"
    )
    (pack / "persona" / "persona.md").write_text("テスト人格。", encoding="utf-8")


def test_api_history_undo_redo_reset(tmp_path: Path):
    _write_pack(tmp_path, "eva")
    (tmp_path / "config.yaml").write_text("character:\n  active: eva\n", encoding="utf-8")
    settings = Settings.load(data_dir=tmp_path)
    app = create_app(settings=settings, token=TOKEN, dev=True)
    with TestClient(app) as c:
        fid = c.post("/v1/affect/feel", headers=H, json={"kind": "joy", "strength": 0.6}).json()[
            "feeling"
        ]["id"]
        h = c.get("/v1/affect/history", headers=H).json()
        assert h["feelings"][0]["id"] == fid and "dopamine" in h["curves"]["hormones"]
        body_ = {"target": "feeling", "id": fid}
        assert c.post("/v1/affect/undo", headers=H, json=body_).json()["status"] == "undone"
        assert c.post("/v1/affect/undo", headers=H, json=body_).status_code == 404
        assert c.post("/v1/affect/redo", headers=H, json=body_).json()["status"] == "active"
        bad = c.post("/v1/affect/undo", headers=H, json={"target": "x", "id": fid})
        assert bad.status_code == 422
        # 初期化は confirm に "reset" が要る(押し間違い防止)
        assert c.post("/v1/affect/reset", headers=H, json={"confirm": "yes"}).status_code == 422
        r = c.post("/v1/affect/reset", headers=H, json={"confirm": "reset"})
        assert r.status_code == 200 and r.json()["feelings"] == 1
        assert c.get("/v1/affect", headers=H).json()["feelings"] == []
        # 値を直接書き換える API は無い
        assert c.post("/v1/affect/set", headers=H, json={}).status_code in (404, 405)
