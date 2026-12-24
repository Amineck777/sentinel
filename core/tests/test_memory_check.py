"""記憶を測る道具(scripts/memory_report.py・scripts/recall_test.py)のテスト。

- 健康診断: 数字が合い、画面に出す報告に記憶の文が混ざらない
- 思い出しテスト: 問いの選び方・言い換えの確かめ・採点・混ざりものの判定・設定の比較
- どちらも、本物の DB を書き換えない
Ollama には繋がない(LLM と埋め込みは偽物)。
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from sentinel_core.db import Store, copy_db
from sentinel_core.memory.longterm import (
    Extraction,
    LongTermStore,
    NewEntity,
    NewEpisode,
    NewFact,
)
from sentinel_core.settings import DEFAULTS

REPO = Path(__file__).resolve().parents[2]
TODAY = date(2026, 12, 22)
CFG: dict[str, Any] = {**DEFAULTS["memory"], "embed_model": "fake"}


def _load(name: str) -> Any:
    """scripts/ のファイルをモジュールとして読む(scripts はパッケージではないため)。"""
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


report = _load("memory_report")
rt = _load("recall_test")

# 話題ごとに1つの次元を持つ偽物の埋め込み。同じ話題なら言い換えても距離 0、違えば 1
TOPICS = [("夕食", "晩ごはん"), ("猫", "ペット"), ("映画", "シネマ"), ("コーヒー",)]


class FakeEmbedder:
    model = "fake"

    async def embed(
        self, texts: Sequence[str], *, query: bool = False, timeout: float | None = None
    ) -> list[list[float]]:
        return [[float(any(w in t for w in ws)) for ws in TOPICS] + [0.01] for t in texts]


def _fact(content: str, **kw: Any) -> NewFact:
    base: dict[str, Any] = {
        "category": "preference",
        "content": content,
        "kind": "fact",
        "confidence": 0.9,
        "importance": 0.5,
        "expires_at": None,
        "source_message_ids": [],
    }
    return NewFact(**{**base, **kw})


def _db(tmp_path: Path) -> Path:
    """事実5件(うち1件はとても大事)・出来事1件・もの2件の DB。"""
    store = Store(tmp_path / "t.db")
    lt = LongTermStore(store.path)
    sid = store.ensure_session(None, "eva")
    store.add_message(sid, "user", "話した", character_id="eva")
    store.add_message(sid, "assistant", "はい", character_id="eva")
    pending = lt.pending_messages(sid)
    lt.save_extraction(
        session_id=sid,
        character_id="eva",
        messages=pending,
        result=Extraction(
            episode=NewEpisode("マスターは映画の感想を話した", 0.5, [m.id for m in pending]),
            facts=[
                _fact("マスターの名前は太郎", importance=0.9),
                _fact("マスターは夕食を軽めにしている"),
                _fact("マスターは猫を飼っている", about=["ミケ"]),
                _fact("マスターは現在、忙しい"),
                _fact("12月28日に実家へ帰る", expires_at="2026-12-28"),
            ],
            entities=[NewEntity("ミケ", "person", []), NewEntity("仕事", "concept", [])],
        ),
        model="eva",
        started_at="2026-12-20T01:00:00Z",
        duration_ms=4000,
    )
    return store.path


def test_copy_db_leaves_source_untouched(tmp_path: Path):
    src = _db(tmp_path)
    copy_db(src, tmp_path / "copy.db")
    with closing(sqlite3.connect(tmp_path / "copy.db")) as c, c:
        c.execute("DELETE FROM facts")
    with closing(sqlite3.connect(src)) as c:
        assert c.execute("SELECT COUNT(*) FROM facts").fetchone()[0] == 5
    with pytest.raises(sqlite3.OperationalError):  # 無い DB を空で作ってしまわない
        copy_db(tmp_path / "none.db", tmp_path / "x.db")
    assert not (tmp_path / "none.db").exists()


def test_report_counts_without_leaking_memory_text(tmp_path: Path):
    text, details = report.report(_db(tmp_path), CFG, TODAY)
    assert "| 事実 | 5 | 0 | 0 | 0 | 5 |" in text
    assert "- 入れたい事実: 1 件" in text
    assert "- その時だけの事実: 1 件" in text
    assert "- 一般的な言葉の人・もの: 1 件" in text
    assert "- 記憶づくり1回: 中央値 4 秒" in text
    # 画面に出す方には記憶の文を入れない。手元のファイルにだけ入れる
    for word in ("太郎", "忙しい", "ミケ", "猫"):
        assert word not in text
    assert "マスターは現在、忙しい" in details


def test_report_fixed_slot_overflow_and_decided_pairs(tmp_path: Path):
    db = _db(tmp_path)
    lt = LongTermStore(db)
    asyncio.run(rt.prepare(db, FakeEmbedder(), lambda n: None))
    with closing(sqlite3.connect(db)) as c:
        ids = [r[0] for r in c.execute("SELECT id FROM facts ORDER BY rowid")]
        # 話題の無い事実どうしは同じ向きになるので、重複の候補になる
        pairs = report.duplicate_pairs(c, lt, "fake", 0.3)
        assert len(pairs) == 3
        a, b = sorted([ids[0], ids[3]])
        c.execute(
            "INSERT INTO mem_proposals(id,kind,item_type,a_id,b_id,status,created_at) "
            "VALUES('p','merge','fact',?,?,'rejected','2026-12-21T00:00:00Z')",
            (a, b),
        )
        assert len(report.duplicate_pairs(c, lt, "fake", 0.3)) == 2  # 決めた組は数えない
    assert "- 入りきらない事実: 1 件" in report.report(db, {**CFG, "fixed_tokens": 3}, TODAY)[0]


def test_pick_targets_skips_fixed_and_expiring(tmp_path: Path):
    targets = rt.pick_targets(_db(tmp_path), 30, TODAY)
    facts = {t["memory"] for t in targets if t["type"] == "fact"}
    assert facts == {
        "マスターは夕食を軽めにしている",
        "マスターは猫を飼っている",
        "マスターは現在、忙しい",
    }
    # 人・ものは、触れている記憶が入れば正解。どの記憶にも触れられていないものは選ばない
    [entity] = [t for t in targets if t["type"] == "entity" and "ミケ" in t["memory"]]
    assert "猫を飼っている" in entity["memory"] and len(entity["accept"]) >= 2
    assert len(rt.pick_targets(tmp_path / "t.db", 2, TODAY)) == 2


def test_write_questions_retries_when_words_remain():
    asked: list[str] = []

    async def ask(system: str, user: str) -> str:
        asked.append(user)
        if "映画" in user:
            return "読めない答え"
        q = "晩ごはんの量どうしてたっけ" if "書いた" in user else "夕食を軽めにしているの覚えてる?"
        return "```json\n" + json.dumps({"question": q}) + "\n```"

    targets = [
        {"memory": m, "type": "fact", "accept": ["x"]}
        for m in ("マスターは夕食を軽めにしている", "マスターは映画が好き")
    ]
    got = asyncio.run(rt.write_questions(targets, ask, lambda n: None))
    assert [q["question"] for q in got] == ["晩ごはんの量どうしてたっけ"]
    assert len(asked) == 3
    assert rt.same_chars("夕食を軽め", "マスターは夕食を軽くした") == 4


def test_measure_judge_and_table(tmp_path: Path):
    db = _db(tmp_path)
    ids = {v: k for k, v in rt.memory_texts(db).items()}
    dinner = ids["マスターは夕食を軽めにしている"]
    questions = [
        {"type": "fact", "question": "晩ごはんの量どうしてたっけ", "accept": [dinner]},
        {"type": "fact", "question": "犬は好きだっけ", "accept": [ids["マスターは猫を飼っている"]]},
    ]
    asyncio.run(rt.prepare(db, FakeEmbedder(), lambda n: None))
    # 意味の検索を使う設定と、使わない設定(距離の上限を負の数にして全部捨てる)を比べる
    configs = [
        ("今の設定", {**CFG, "recall_follow_relations": False}),
        ("意味なし", {**CFG, "recall_follow_relations": False, "recall_max_distance": -1}),
    ]
    scores, note = asyncio.run(rt.measure(db, FakeEmbedder(), configs, questions, "eva"))
    assert scores[0].hits == [True, False] and scores[1].hits == [False, False]
    assert scores[0].ranks == [1]
    assert dinner in scores[0].daily[rt.DAILY.index("晩ごはん何にしよう")]
    assert "中央値" in note

    asked: list[str] = []

    async def ask(system: str, user: str) -> str:
        asked.append(user)
        return '{"related": [1]}' if "晩ごはん" in user else '{"related": []}'

    judged: dict[tuple[str, str], bool] = {}
    texts = rt.memory_texts(db)
    asyncio.run(rt.judge_daily(scores, judged, texts, ask))
    first = len(asked)
    assert judged[("晩ごはん何にしよう", dinner)] is True
    asyncio.run(rt.judge_daily(scores, judged, texts, ask))
    assert len(asked) == first  # 一度決めた組は聞き直さない

    bad, total, unknown = rt.noise(scores[0], judged)
    assert (bad, unknown) == (total - 1, 0)
    table = rt.score_table(scores, questions, judged)
    assert "| 今の設定 | 1/2(50%) |" in table and "+0 / -1" in table
    assert "夕食" not in table

    rt.save_judged(tmp_path / "judged.yaml", judged, texts)
    assert rt.load_judged(tmp_path / "judged.yaml") == judged


def test_load_questions_drops_deleted_and_blank(tmp_path: Path):
    path = tmp_path / "cases.yaml"
    questions = [
        {"question": "ある", "accept": ["a", "gone"]},
        {"question": "もう無い", "accept": ["gone"]},
        {"question": "", "accept": ["a"]},  # マスターが空にした問い
    ]
    rt.write_yaml(path, {"questions": questions}, "説明")
    usable, skipped = rt.load_questions(path, {"a"})
    assert [q["question"] for q in usable] == ["ある"] and skipped == 1
    with pytest.raises(SystemExit):
        rt.load_questions(tmp_path / "none.yaml", {"a"})


def test_overrides_accepts_only_recall_settings():
    two = ["memory.recall_max_episodes=5", "memory.recall_keyword_topic_only=true"]
    first, second = {"recall_max_episodes": 5}, {"recall_keyword_topic_only": True}
    assert rt.variants(two, each=True) == [first, second, {**first, **second}]
    assert rt.variants(two, each=False) == [{**first, **second}]
    assert rt.variants([], each=True) == []
    assert rt.overrides(["memory.recall_max_distance=0.5"]) == {"recall_max_distance": 0.5}
    for bad in ("memory.recall_max_distans=0.5", "llm.chat_model=x", "memory.dedup_max_distance"):
        with pytest.raises(SystemExit):
            rt.overrides([bad])
