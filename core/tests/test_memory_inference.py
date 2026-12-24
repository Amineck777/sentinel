"""記憶のグラフ 段階3(後半)の検査: AI が記憶どうしの関係を推測する線。

- LLM の答えを寛容に読む(知らない種類・範囲外の組は捨てる、確かさは 0.7 まで)
- どの組も一度だけ聞く(後から来た記憶を処理するときに、済んだ記憶とだけ組にする)
- 何かの線がある組・却下した組は聞かない。「合っている」「違う」は取り消せる
- チャット中は聞かない(GPU を会話に譲る)
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.character.registry import CharacterRegistry
from sentinel_core.db import Store
from sentinel_core.memory.graph import MemoryGraph
from sentinel_core.memory.inferrer import MAX_CONFIDENCE, InferenceError, Pair, parse
from sentinel_core.memory.longterm import (
    Extraction,
    LongTermStore,
    NewEntity,
    NewEpisode,
    NewFact,
)
from sentinel_core.memory.scheduler import MemoryScheduler
from sentinel_core.settings import Settings

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}

# 話題ごとの向き。同じ話題の語を含む文は近く、違う話題は遠い(距離 1)
TOPICS = (("Python", "機械学習", "AI"), ("猫",), ("コーヒー",))


class TopicEmbedder:
    model = "topic-embed"

    async def embed(
        self, texts: Sequence[str], query: bool = False, timeout: float | None = None
    ) -> list[list[float]]:
        out = []
        for t in texts:
            v = [1.0 if any(w in t for w in ws) else 0.0 for ws in TOPICS]
            v.append(0.2 + 0.01 * len(t))  # 同じ話題でも少しずらす(まとめ・同一視されないように)
            out.append(v)
        return out


class RelLLM:
    """関係の推測に、決まった答えを返す LLM。聞かれた組の数を覚えておく。"""

    def __init__(self, answer: dict[str, Any] | str | None = None) -> None:
        self.answer = answer
        self.asked: list[int] = []  # 呼び出しごとの組の数

    async def complete_json(self, messages: list[dict[str, str]], model: str | None = None) -> str:
        user = messages[1]["content"]
        self.asked.append(user.count("    B: "))
        if isinstance(self.answer, str):
            return self.answer
        if self.answer is not None:
            return json.dumps(self.answer, ensure_ascii=False)
        # 既定: 1番目の組を「A が B の原因」と答える
        return json.dumps(
            {"relations": [{"pair": 1, "type": "causes", "from": "A", "confidence": 0.9}]}
        )


def _setup(tmp_path: Path) -> tuple[Store, LongTermStore, MemoryGraph]:
    store = Store(tmp_path / "t.db")
    return store, LongTermStore(store.path), MemoryGraph(store.path)


def _remember(
    store: Store,
    lt: LongTermStore,
    facts: list[str],
    episode: str | None = None,
    entities: Sequence[NewEntity] = (),
) -> None:
    sid = store.ensure_session(None, "eva")
    store.add_message(sid, "user", "話した", character_id="eva")
    store.add_message(sid, "assistant", "はい", character_id="eva")
    pending = lt.pending_messages(sid)
    ids = [m.id for m in pending]
    lt.save_extraction(
        session_id=sid,
        character_id="eva",
        messages=pending,
        result=Extraction(
            episode=NewEpisode(episode, 0.5, ids) if episode else None,
            facts=[NewFact("work", f, "fact", 0.8, 0.5, None, ids) for f in facts],
            entities=list(entities),
        ),
        model="eva",
        started_at="2026-11-29T01:00:00Z",
        duration_ms=1,
    )


def _sched(store: Store, lt: LongTermStore, llm: Any, **kw: Any) -> MemoryScheduler:
    return MemoryScheduler(
        lt,
        llm,
        CharacterRegistry(store.path.parent / "characters"),
        "base",
        startup_delay_seconds=-1,
        embedder=TopicEmbedder(),
        similar_max_distance=0,  # 意味が近い線は張らない(推測の組の候補を減らさないため)
        dedup_max_distance=0,  # 同じ話題の事実を、言い換えとしてまとめない
        **kw,
    )


def _run(sched: MemoryScheduler) -> int:
    async def go() -> int:
        await sched.index_embeddings()
        return await sched.infer_relations()

    return asyncio.run(go())


def _db(store: Store) -> sqlite3.Connection:
    c = sqlite3.connect(store.path)
    c.row_factory = sqlite3.Row
    return c


def _inferred(store: Store) -> list[dict[str, Any]]:
    with closing(_db(store)) as c:
        return [
            dict(r)
            for r in c.execute(
                "SELECT e.*, s.label AS src_label, d.label AS dst_label FROM mem_edges e "
                "JOIN mem_nodes s ON s.id=e.src JOIN mem_nodes d ON d.id=e.dst "
                "WHERE e.type NOT IN ('mentions','precedes','supersedes','similar_to')"
            )
        ]


# --- 答えを読む ---


def _pairs(n: int) -> list[Pair]:
    return [Pair(f"a{i}", "fact", "A", f"b{i}", "goal", "B", 0.3) for i in range(1, n + 1)]


def test_parse_keeps_valid_relations_and_caps_confidence():
    text = """```json
    {"relations": [
      {"pair": 1, "type": "develops_into", "from": "A", "confidence": 0.95,
       "reason": "勉強が進んだ"},
      {"pair": 2, "type": "part_of", "from": "B", "confidence": "高い"},
      {"pair": 2, "type": "causes"},
      {"pair": 3, "type": "contradicts"},
      {"pair": 9, "type": "causes"},
      {"pair": "1", "type": "causes"},
      "なし"
    ]}```"""
    rels = parse(text, _pairs(3))
    assert [(r.src, r.dst, r.type, r.confidence) for r in rels] == [
        ("a1", "b1", "develops_into", MAX_CONFIDENCE),  # 上限 0.7
        ("b2", "a2", "part_of", 0.5),  # from B は逆向き。読めない確かさは 0.5
    ]
    assert rels[0].reason == "勉強が進んだ" and rels[1].reason == "AI の推測"
    assert parse('{"relations": []}', _pairs(1)) == []
    with pytest.raises(InferenceError):
        parse("関係はありません", _pairs(1))


# --- 推測の流れ ---


def test_entities_get_embeddings_with_kind_and_aliases(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    _remember(store, lt, [], "話", [NewEntity("田中さん", "person", ["田中部長"])])
    texts = {t for _, _, t in lt.missing_embeddings("m")}
    assert "人物: 田中さん(別名: 田中部長)" in texts


def test_each_pair_is_asked_once_and_saved_as_inferred(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, ["マスターは Python を勉強している"])
    _remember(store, lt, ["マスターは機械学習の本を買った"])
    _remember(store, lt, ["マスターは猫を飼っている"])  # 話題が遠いので組にならない
    llm = RelLLM()
    assert _run(_sched(store, lt, llm)) == 1
    assert llm.asked == [1]  # 1つ目は相手がいない。2つ目が1つ目と組になる。猫は遠い
    [edge] = _inferred(store)
    assert edge["origin"] == "inferred" and edge["confidence"] == MAX_CONFIDENCE
    assert (edge["src_label"], edge["dst_label"]) == (
        "マスターは機械学習の本を買った",
        "マスターは Python を勉強している",
    )
    [batch] = [b for b in g.changes() if b["actor"] == "inferrer"]
    assert batch["reason"].startswith("関係を推測した")

    # もう一度動かしても聞かない(聞き終えた印)
    assert _run(_sched(store, lt, llm)) == 0
    assert llm.asked == [1]

    # 新しい記憶は、聞き終えた記憶とだけ組になる
    _remember(store, lt, [], entities=[NewEntity("AIエンジニアになる", "goal")])
    _run(_sched(store, lt, llm))
    assert llm.asked == [1, 2]


def test_rejected_pair_is_never_asked_again_and_judging_is_undoable(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, ["マスターは Python を勉強している"])
    _remember(store, lt, ["マスターは機械学習の本を買った"])
    llm = RelLLM()
    _run(_sched(store, lt, llm))
    [edge] = _inferred(store)

    done = g.judge_edge(edge["id"], True)
    assert _inferred(store)[0]["origin"] == "confirmed"
    assert _inferred(store)[0]["confidence"] == 1.0
    g.undo(done["batch_id"])
    assert _inferred(store)[0]["origin"] == "inferred"

    g.judge_edge(edge["id"], False)
    assert _inferred(store)[0]["status"] == "rejected"
    assert g.graph()["edges"] == []  # 却下した線は描かない
    fact = next(n for n in g.graph()["nodes"] if "機械学習" in n["label"])
    assert g.get_item("fact", fact["id"])["edges"] == []  # 詳細にも出さない

    # 推測をやり直しても(印を消しても)、却下した組は聞かない
    with closing(_db(store)) as c, c:
        c.execute("UPDATE mem_nodes SET inferred_model=NULL")
    _run(_sched(store, lt, llm))
    assert llm.asked == [1]
    assert len(_inferred(store)) == 1


def test_broken_answer_marks_nodes_and_busy_chat_waits(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    _remember(store, lt, ["マスターは Python を勉強している"])
    _remember(store, lt, ["マスターは機械学習の本を買った"])

    # チャット中は聞かない(印も付けないので、あとで聞く)
    busy = _sched(store, lt, RelLLM(), is_busy=lambda: True)
    assert _run(busy) == 0
    with closing(_db(store)) as c:
        assert (
            c.execute("SELECT COUNT(*) FROM mem_nodes WHERE inferred_model IS NULL").fetchone()[0]
            == 2
        )

    # 読めない答えでも、同じ組を何度も聞き続けないように聞いたことにする
    llm = RelLLM("関係はよく分かりません")
    assert _run(_sched(store, lt, llm)) == 0
    assert _run(_sched(store, lt, llm)) == 0
    assert llm.asked == [1]


def test_infer_can_be_turned_off(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    _remember(store, lt, ["マスターは Python を勉強している"])
    _remember(store, lt, ["マスターは機械学習の本を買った"])
    llm = RelLLM()
    assert _run(_sched(store, lt, llm, infer_nodes_per_run=0)) == 0
    assert llm.asked == []


def test_edge_judge_api(tmp_path: Path):
    settings = Settings.load(data_dir=tmp_path)
    store = Store(settings.db_path)
    lt = LongTermStore(store.path)
    _remember(store, lt, ["マスターは Python を勉強している"])
    _remember(store, lt, ["マスターは機械学習の本を買った"])
    _run(_sched(store, lt, RelLLM()))
    [edge] = _inferred(store)
    app = create_app(settings=settings, token=TOKEN, dev=True)
    with TestClient(app) as c:
        assert c.post("/v1/memory/edges/nope/confirm", headers=H).status_code == 404
        assert c.post(f"/v1/memory/edges/{edge['id']}/reject", headers=H).status_code == 200
        r = c.post(f"/v1/memory/edges/{edge['id']}/confirm", headers=H)
        assert r.status_code == 400  # 却下したものは確かめられない(先に取り消す)


# --- 夜にまとめて推測する(記憶まわりの調整 段2) ---


def test_inference_waits_for_the_night_and_clears_backlog(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    llm = RelLLM({"relations": []})
    sched = _sched(store, lt, llm, infer_nodes_per_run=1)
    night = [True]
    sched.attach_night(lambda: night[0])
    # 会話どうしが別なら「同じ会話で出た」線が無いので、組が推測の候補になる
    for text in ("機械学習の勉強", "機械学習の本", "機械学習の仕事"):
        _remember(store, lt, [text])

    async def go() -> None:
        await sched.index_embeddings()
        await sched.run_pending()
        assert llm.asked == []  # 昼は推測しない
        assert await sched.infer_backlog(0) == 0  # 時間が無ければ始めない
        assert lt.nodes_to_infer("topic-embed", 10)
        # 1回に1件ずつでも、時間のあるかぎり残りが無くなるまで続ける
        assert await sched.infer_backlog(60) == 0
        assert llm.asked and not lt.nodes_to_infer("topic-embed", 10)
        # 夜に任せないときは、今までどおり会話の区切りで推測する
        night[0] = False
        _remember(store, lt, ["機械学習の試験"])
        before = len(llm.asked)
        await sched.run_pending()
        assert len(llm.asked) > before

    asyncio.run(go())


def test_backlog_does_not_start_while_chatting(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    sched = _sched(store, lt, RelLLM(), is_busy=lambda: True)
    assert asyncio.run(sched.infer_backlog(60)) is None
