"""疑似感情 PR5 のテスト:キャラ自身の事実(self_facts)と、長期の揺らぎ(アロスタシス)。"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from sentinel_core.character.registry import CharacterRegistry
from sentinel_core.emotion import allostasis, body, judge, memo
from sentinel_core.emotion.engine import AffectEngine
from sentinel_core.memory.extractor import build_messages
from sentinel_core.memory.longterm import LongTermStore
from sentinel_core.memory.recall import Recaller
from sentinel_core.memory.scheduler import MemoryScheduler
from sentinel_core.memory.store import Store

JST = timezone(timedelta(hours=9))


def _params() -> body.BodyParams:
    p = body.params_from({})
    return body.BodyParams(**{**p.__dict__, "tz": JST})


def _at(day: int, hh: int, mm: int = 0) -> datetime:
    return datetime(2026, 12, 1, hh, mm, tzinfo=JST) + timedelta(days=day)


# --- 自身の事実の読み取り ---


def test_parse_self_facts():
    got = judge.parse(
        {
            "self_facts": [
                {"content": "エヴァは星の話をするのが好き"},
                "エヴァは雨の音が落ち着くと感じる",
                {"content": ""},
                {"content": "あ" * 200},  # 長すぎる
                {"content": "三つ目"},
            ]
        }
    )
    assert got is not None
    assert got.self_facts == ["エヴァは星の話をするのが好き", "エヴァは雨の音が落ち着くと感じる"]
    assert got.empty  # 気持ちと関係は空(自身の事実は記憶の側で保存する)


def test_prompt_asks_for_self_facts_without_persona_settings():
    msgs, _ = build_messages([], [], "エヴァ", with_affect=True)
    system = msgs[0]["content"]
    assert "self_facts" in system and "エヴァは星の話をするのが好き" in system
    assert "設定(名前・年齢・見た目・役割・話し方)" in system


# --- 記憶づくり → 保存 → 思い出し ---


class SelfLLM:
    def __init__(self, self_facts: list[str]) -> None:
        self.self_facts = self_facts

    async def stream_chat(self, messages, *, model=None) -> AsyncIterator[str]:
        yield json.dumps(
            {
                "episode": {"summary": "マスターと星の話をした", "importance": 0.4},
                "facts": [
                    {
                        "category": "preference",
                        "content": "マスターは天体観測が好き",
                        "importance": 0.9,
                        "sources": [1],
                    }
                ],
                "corrections": [],
                "affect": {"emotions": [], "self_facts": self.self_facts},
            },
            ensure_ascii=False,
        )

    async def is_reachable(self) -> bool:
        return True


def _pack(root: Path, cid: str) -> None:
    pack = root / "characters" / cid
    (pack / "persona").mkdir(parents=True)
    (pack / "character.yaml").write_text(
        f"schema_version: 1\nid: {cid}\ndisplay_name: {cid}\n", encoding="utf-8"
    )
    (pack / "persona" / "persona.md").write_text("テスト人格。", encoding="utf-8")


def _remember(tmp_path: Path, facts: list[str]) -> tuple[Store, LongTermStore]:
    _pack(tmp_path, "eva")
    store = Store(tmp_path / "s.db")
    sid = store.ensure_session(None, "eva")
    store.add_message(sid, "user", "今夜は星がきれいだね", character_id="eva")
    store.add_message(sid, "assistant", "はい、マスター。星のお話は好きです", character_id="eva")
    lt = LongTermStore(store.path)
    sched = MemoryScheduler(
        lt,
        SelfLLM(facts),
        CharacterRegistry(tmp_path / "characters"),
        "base",
        startup_delay_seconds=-1,
    )
    sched.attach_affect(AffectEngine(store.path, lambda cid: _params() if cid == "eva" else None))
    asyncio.run(sched.run_pending())
    return store, lt


def test_self_facts_are_kept_apart_and_recalled_only_for_that_character(tmp_path: Path):
    store, lt = _remember(tmp_path, ["eva は星の話をするのが好き"])
    with sqlite3.connect(store.path) as c:
        rows = c.execute(
            "SELECT content, subject, source_character_id, kind FROM facts ORDER BY content"
        ).fetchall()
    assert ("eva は星の話をするのが好き", "self", "eva", "inference") in rows
    assert ("マスターは天体観測が好き", "master", "eva", "fact") in rows
    # 記憶づくりに見せる「すでに覚えていること」・固定枠には、自身の事実は入らない
    assert [f["content"] for f in lt.active_facts()] == ["マスターは天体観測が好き"]

    recaller = Recaller(lt, None)
    eva = asyncio.run(recaller.recall("星の話", "eva"))
    assert eva.block is not None
    assert "## あなた自身について、これまでの会話で分かってきたこと" in eva.block
    assert "- eva は星の話をするのが好き" in eva.block
    other = asyncio.run(recaller.recall("星の話", "yuuka"))
    assert other.block is None or "星の話をするのが好き" not in other.block


def test_similar_self_fact_is_not_added_twice(tmp_path: Path):
    store, lt = _remember(tmp_path, ["eva は星の話をするのが好き"])
    sid = store.ensure_session(None, "eva")
    store.add_message(sid, "user", "また星の話をしよう", character_id="eva")
    store.add_message(sid, "assistant", "はい、ぜひ", character_id="eva")
    sched = MemoryScheduler(
        lt,
        SelfLLM(["eva は星の話をするのが好き"]),
        CharacterRegistry(tmp_path / "characters"),
        "base",
        startup_delay_seconds=-1,
    )
    sched.attach_affect(AffectEngine(store.path, lambda cid: _params()))
    asyncio.run(sched.run_pending())
    with sqlite3.connect(store.path) as c:
        n = c.execute("SELECT count(*) FROM facts WHERE subject='self'").fetchone()[0]
    assert n == 1


# --- 長期の揺らぎ(allostasis.py) ---


def test_target_and_step():
    assert allostasis.target(0.0) == 0.0
    assert allostasis.target(0.5) == allostasis.MAX
    assert 0 < allostasis.target(0.05) < allostasis.MAX
    # 半減期で半分近づく
    assert allostasis.step(0.0, 0.1, allostasis.HALF_LIFE_DAYS) == pytest.approx(0.05)
    assert allostasis.step(0.08, 0.0, allostasis.HALF_LIFE_DAYS) == pytest.approx(0.04)
    assert allostasis.step(0.08, 0.0, 0) == 0.08


def test_calm_day_has_little_stress():
    now = _at(0, 20)
    assert allostasis.daily_stress(body.BodyState(), now, _params()) < allostasis.FLOOR


class Clock:
    def __init__(self, t: datetime) -> None:
        self.t = t

    def __call__(self) -> datetime:
        return self.t


def test_weeks_of_stress_raise_cortisol_set_point_and_calm_brings_it_back(tmp_path: Path):
    clock = Clock(_at(0, 9))
    store = Store(tmp_path / "s.db")
    eng = AffectEngine(store.path, lambda cid: _params(), clock=clock)

    def drift() -> float:
        snap = eng.snapshot("eva")
        assert snap is not None
        return float(snap["allostasis"]["cortisol"])

    # 2週間、毎日きつい日(朝・昼・夕にストレス)
    for day in range(14):
        for hh in (9, 13, 18):
            clock.t = _at(day, hh)
            eng.pulse("eva", "cortisol", 0.25, source="test")
            eng.on_turn("eva", "今日も大変だった")
    stressed = drift()
    assert 0.04 < stressed <= allostasis.MAX
    snap = eng.snapshot("eva")
    assert snap is not None and "最近ずっと張りつめている" in snap["memo"]
    # その後3週間、穏やかに話すだけ
    for day in range(14, 35):
        clock.t = _at(day, 20)
        eng.on_turn("eva", "こんばんは")
    assert drift() < stressed / 3


def test_memo_mentions_long_tension_only_with_drift():
    now = _at(0, 12)
    p = _params()
    lv = body.levels(body.BodyState(), now, p)
    assert "最近ずっと" not in memo.compose("エヴァ", lv, p, [])
    tense = body.BodyParams(**{**p.__dict__, "drift": {"cortisol": 0.06}})
    lv2 = body.levels(body.BodyState(), now, tense)
    assert "最近ずっと張りつめている" in memo.compose("エヴァ", lv2, tense, [])
