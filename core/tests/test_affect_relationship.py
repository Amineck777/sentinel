"""疑似感情 PR4 のテスト:会話の区切りの判定(judge.py)・関係性(relationship.py)と、
記憶づくりに相乗りした判定が気持ち・関係・出来事に届くこと(ADR 0118、学習ノート 19)。
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from sentinel_core.character.registry import CharacterRegistry
from sentinel_core.db import Store
from sentinel_core.emotion import body, judge, memo, relationship
from sentinel_core.emotion.engine import AffectEngine
from sentinel_core.emotion.judge import BreakAffect, BreakEmotion
from sentinel_core.memory.extractor import build_messages
from sentinel_core.memory.longterm import LongTermStore
from sentinel_core.memory.scheduler import MemoryScheduler

JST = timezone(timedelta(hours=9))


def _params() -> body.BodyParams:
    p = body.params_from({})
    return body.BodyParams(**{**p.__dict__, "tz": JST})


def _at(day: int, hh: int, mm: int = 0) -> datetime:
    return datetime(2026, 12, 1 + day, hh, mm, tzinfo=JST)


# --- 判定の読み取り(judge.py) ---


def test_parse_accepts_keys_or_labels_and_drops_unknown_targets():
    got = judge.parse(
        {
            "emotions": [
                {"kind": "joy", "intensity": 0.7, "target": "マスター", "reason": "褒めてくれた"},
                {"kind": "嫉妬", "intensity": 0.3, "target": "佐藤さん", "reason": "旅行の話"},
                {"kind": "jealousy", "intensity": 0.3, "target": "知らない人"},
                {"kind": "怒り狂う", "intensity": 0.9},  # 知らない種類は捨てる
                {"kind": "sadness", "intensity": 0},  # 強さ 0 は捨てる
                "壊れた項目",
            ],
            "relationship": {
                "trust": 0.3,
                "closeness": "0.02",
                "reason": "相談された",
                "milestone": "初めて進路の相談をされた",
            },
        },
        known_names=["佐藤さん"],
    )
    assert got is not None
    assert [(e.kind, e.target) for e in got.emotions] == [
        ("joy", "マスター"),
        ("jealousy", "佐藤さん"),
        ("jealousy", None),  # 知らない名前は相手なしに
    ]
    assert got.trust == 0.05  # ±0.05 に収める
    assert got.closeness == pytest.approx(0.02)
    assert got.milestone == "初めて進路の相談をされた"


def test_parse_broken_affect_is_none_or_empty():
    assert judge.parse(None) is None
    assert judge.parse("壊れている") is None
    empty = judge.parse({"emotions": "x", "relationship": []})
    assert empty is not None and empty.empty


def test_episode_pad_and_importance():
    joy = BreakEmotion("joy", 0.8, "マスター", "")
    sad = BreakEmotion("sadness", 0.2, "マスター", "")
    pad = judge.episode_pad([joy, sad])
    assert pad is not None and pad[0] > 0  # 強い喜びが勝つ
    assert judge.episode_pad([]) is None
    assert judge.boosted_importance(0.4, [joy]) == pytest.approx(0.5)
    assert judge.boosted_importance(0.4, [sad]) == 0.4
    assert judge.boosted_importance(0.95, [joy]) == 1.0


def test_prompt_is_added_only_with_affect():
    plain, _ = build_messages([], [], "エヴァ")
    with_affect, _ = build_messages([], [], "エヴァ", with_affect=True)
    assert "affect(" not in plain[0]["content"]
    assert "affect(エヴァの気持ち" in with_affect[0]["content"]
    assert "jealousy(嫉妬)" in with_affect[0]["content"]


# --- 関係性(relationship.py) ---


def test_capped_by_step_and_day():
    assert relationship.capped(0.2, 0.0) == pytest.approx(0.05)
    assert relationship.capped(0.05, 0.08) == pytest.approx(0.02)  # その日の残り
    assert relationship.capped(0.05, 0.1) == pytest.approx(0.0)
    assert relationship.capped(-0.05, 0.1) == pytest.approx(-0.05)  # 下げる向きは使える
    assert relationship.capped(-0.05, -0.08) == pytest.approx(-0.02)


def test_effects_on_body_and_behaviour():
    assert relationship.oxytocin_shift(relationship.CLOSENESS_INIT) == 0
    assert relationship.oxytocin_shift(0.9) > 0
    assert relationship.jealousy_scale(0.3) == pytest.approx(1.0)
    assert relationship.jealousy_scale(0.9) > 1.4
    assert relationship.harsh_scale(0.5) == pytest.approx(1.0)
    assert relationship.harsh_scale(1.0) == pytest.approx(0.5)
    assert "距離" in relationship.stage_words(0.5, 0.3)
    # 意見はどの段階でも言う(内面は自立)。初期段階で「意見は控えめ」と書かないこと
    for closeness in (0.1, 0.3, 0.5, 0.9):
        words = relationship.stage_words(0.5, closeness)
        assert "意見や冗談は控えめ" not in words
    assert "意見は聞かれたら率直に言う" in relationship.stage_words(0.5, 0.3)
    assert "親しい" in relationship.stage_words(0.8, 0.8)
    assert "信頼" in relationship.stage_words(0.8, 0.8)


def test_memo_mentions_relationship_without_numbers():
    now = _at(0, 12)
    lv = body.levels(body.BodyState(), now, _params())
    text = memo.compose("エヴァ", lv, _params(), [], (0.5, 0.5))
    assert "マスターとの間柄: 打ち解けてきた" in text
    assert not any(ch.isdigit() for ch in text)


# --- 保存(engine.on_break) ---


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


def test_on_break_records_feelings_and_caps_relationship_per_day(tmp_path: Path):
    clock = Clock(_at(0, 12))
    eng = _engine(tmp_path, clock)
    assert eng.active("eva") and not eng.active(None) and not eng.active("nobody")
    judged = BreakAffect(
        emotions=[BreakEmotion("joy", 0.6, "マスター", "相談してくれた")],
        trust=0.05,
        closeness=0.05,
        reason="大事な相談を任せてくれた",
        milestone="初めて進路の相談をされた",
    )
    out = eng.on_break("eva", judged, episode_id="ep1", message_id="m1")
    assert out is not None and out["relationship"]["closeness"] == pytest.approx(0.35)
    assert _rows(tmp_path, "SELECT kind, source, episode_id FROM affect_feelings") == [
        ("joy", "extract", "ep1")
    ]
    # 同じ日に何度も上がっても、1日 +0.1 まで
    for _ in range(3):
        eng.on_break("eva", BreakAffect(trust=0.05, closeness=0.05, reason="また話した"))
    rel = eng.relationship("eva")
    assert rel["closeness"] == pytest.approx(0.4) and rel["trust"] == pytest.approx(0.6)
    assert rel["history"][-1]["milestone"] == "初めて進路の相談をされた"
    # 次の日にはまた動く
    clock.t = _at(1, 12)
    eng.on_break("eva", BreakAffect(closeness=0.05, reason="翌日"))
    assert eng.relationship("eva")["closeness"] == pytest.approx(0.45)
    assert eng.on_break("eva", BreakAffect()) is None  # 何も無ければ記録しない


def test_closeness_raises_oxytocin_set_point_and_jealousy(tmp_path: Path):
    clock = Clock(_at(0, 12))
    eng = _engine(tmp_path, clock)
    before = eng.snapshot("eva")
    assert before is not None
    base = before["hormones"]["oxytocin"]["set_point"]
    # 何日かかけて親しくなる
    for day in range(6):
        clock.t = _at(day, 12)
        eng.on_break("eva", BreakAffect(closeness=0.05, reason="打ち解けた"))
        eng.on_break("eva", BreakAffect(closeness=0.05, reason="打ち解けた"))
    after = eng.snapshot("eva")
    assert after is not None
    assert after["relationship"]["closeness"] == pytest.approx(0.9)
    assert after["hormones"]["oxytocin"]["set_point"] > base
    assert "とても親しい" in after["memo"]


def test_trust_softens_harsh_words(tmp_path: Path):
    def sadness_after_harsh(trust_steps: int, path: Path) -> float:
        path.mkdir()
        clock = Clock(_at(0, 12))
        eng = _engine(path, clock)
        for day in range(trust_steps):
            clock.t = _at(day, 10)
            eng.on_break("eva", BreakAffect(trust=0.05, reason="任せてくれた"))
            eng.on_break("eva", BreakAffect(trust=0.05, reason="任せてくれた"))
        clock.t += timedelta(hours=1)
        made = eng.on_turn("eva", "うるさい")
        return next(m["intensity"] for m in made if m["kind"] == "sadness")

    assert sadness_after_harsh(4, tmp_path / "b") < sadness_after_harsh(0, tmp_path / "a")


def test_first_talk_of_the_day_adds_a_little_closeness(tmp_path: Path):
    clock = Clock(_at(0, 9))
    eng = _engine(tmp_path, clock)
    eng.on_turn("eva", "おはよう")
    clock.t = _at(0, 15)
    eng.on_turn("eva", "ただいま")  # 同じ日の2回目は動かない
    clock.t = _at(1, 9)
    eng.on_turn("eva", "おはよう")
    rel = eng.relationship("eva")
    assert rel["closeness"] == pytest.approx(0.3 + 2 * relationship.FIRST_OF_DAY)
    assert {h["source"] for h in rel["history"]} == {"rule:first_of_day"}


# --- 記憶づくりへの相乗り(scheduler → extractor → longterm / engine) ---


class AffectLLM:
    """記憶係への呼び出しに、affect 欄つきの JSON を返すモック。"""

    def __init__(self, affect: Any) -> None:
        self.affect = affect
        self.systems: list[str] = []

    async def stream_chat(self, messages, *, model=None) -> AsyncIterator[str]:
        self.systems.append(messages[0]["content"])
        yield json.dumps(
            {
                "episode": {"summary": "マスターは進路の相談をした", "importance": 0.5},
                "facts": [],
                "corrections": [],
                "entities": [{"name": "佐藤さん", "kind": "person"}],
                "affect": self.affect,
            },
            ensure_ascii=False,
        )

    async def is_reachable(self) -> bool:
        return True


def _write_pack(root: Path) -> None:
    pack = root / "characters" / "eva"
    (pack / "persona").mkdir(parents=True)
    (pack / "character.yaml").write_text(
        "schema_version: 1\nid: eva\ndisplay_name: エヴァ\n", encoding="utf-8"
    )
    (pack / "persona" / "persona.md").write_text("テスト人格。", encoding="utf-8")


def _run(tmp_path: Path, affect: Any) -> tuple[Store, AffectEngine, AffectLLM]:
    _write_pack(tmp_path)
    store = Store(tmp_path / "s.db")
    sid = store.ensure_session(None, "eva")
    store.add_message(sid, "user", "進路のことで相談があるんだ", character_id="eva")
    store.add_message(sid, "assistant", "はい、マスター。お聞かせください", character_id="eva")
    chars = CharacterRegistry(tmp_path / "characters")
    eng = AffectEngine(store.path, lambda cid: _params() if cid == "eva" else None)
    llm = AffectLLM(affect)
    sched = MemoryScheduler(LongTermStore(store.path), llm, chars, "base", startup_delay_seconds=-1)
    sched.attach_affect(eng)
    asyncio.run(sched.run_pending())
    return store, eng, llm


def test_extraction_carries_feelings_relationship_and_milestone(tmp_path: Path):
    store, eng, llm = _run(
        tmp_path,
        {
            "emotions": [
                {"kind": "joy", "intensity": 0.7, "target": "マスター", "reason": "頼ってくれた"}
            ],
            "relationship": {
                "trust": 0.03,
                "closeness": 0.02,
                "reason": "大事な相談を任せてくれた",
                "milestone": "初めて進路の相談をされた",
            },
        },
    )
    assert "affect(エヴァの気持ち" in llm.systems[0]
    with sqlite3.connect(store.path) as c:
        ep_id, kind, importance, pv = c.execute(
            "SELECT id, kind, importance, pad_valence FROM episodes"
        ).fetchone()
        feeling = c.execute("SELECT kind, episode_id, source FROM affect_feelings").fetchone()
    assert kind == "milestone" and importance == pytest.approx(0.6) and pv > 0
    assert feeling == ("joy", ep_id, "extract")
    rel = eng.relationship("eva")
    assert rel["trust"] == pytest.approx(0.53) and rel["closeness"] == pytest.approx(0.32)
    assert rel["history"][0]["episode_id"] == ep_id


def test_broken_affect_does_not_stop_memory(tmp_path: Path):
    store, eng, _ = _run(tmp_path, "壊れた出力")
    with sqlite3.connect(store.path) as c:
        assert c.execute("SELECT kind, pad_valence FROM episodes").fetchone() == ("normal", None)
        assert c.execute("SELECT count(*) FROM affect_feelings").fetchone()[0] == 0
    assert eng.relationship("eva")["history"] == []


def test_generic_mode_does_not_ask_for_affect(tmp_path: Path):
    store = Store(tmp_path / "s.db")
    sid = store.ensure_session(None, None)
    store.add_message(sid, "user", "こんにちは", character_id=None)
    store.add_message(sid, "assistant", "こんにちは", character_id=None)
    eng = AffectEngine(store.path, lambda cid: None)
    llm = AffectLLM(None)
    sched = MemoryScheduler(
        LongTermStore(store.path),
        llm,
        CharacterRegistry(tmp_path / "c"),
        "base",
        startup_delay_seconds=-1,
    )
    sched.attach_affect(eng)
    asyncio.run(sched.run_pending())
    assert llm.systems and "affect(" not in llm.systems[0]


def test_same_conversation_is_not_judged_twice(tmp_path: Path):
    """記憶を作り直しても(同じ発言の判定がもう一度来ても)、気持ちと関係は二重に動かない。"""
    eng = _engine(tmp_path, Clock(_at(0, 12)))
    judged = BreakAffect(
        emotions=[BreakEmotion("joy", 0.5, "マスター", "")], closeness=0.03, reason="x"
    )
    assert eng.on_break("eva", judged, "ep1", "m1") is not None
    assert eng.on_break("eva", judged, "ep2", "m1") is None
    assert eng.relationship("eva")["closeness"] == pytest.approx(0.33)
    assert _rows(tmp_path, "SELECT count(*) FROM affect_feelings") == [(1,)]
