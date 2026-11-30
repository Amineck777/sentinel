"""記憶のグラフ 段階4の検査: 関係をたどって思い出す・参照履歴。

- 検索で見つかった記憶(種)から関係を1段たどり、その先の記憶も入れる
- AI の推測の線(まだ確かめていない)は弱く効く。却下した線・忘れた記憶は通らない
- 同じ人・ものに触れている、ほかの記憶へも渡る(「もの」を経由)
- ほかのキャラとの出来事へは渡らない。設定で切れる
- 返答ごとに、入れた記憶と道すじ(枠・種・線)を残し、記憶の窓の API で読める
- 完全に削除した記憶は、参照履歴からも外れる
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator, Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.memory import graph as g
from sentinel_core.memory.graph import MemoryGraph
from sentinel_core.memory.longterm import (
    Extraction,
    LongTermStore,
    NewEntity,
    NewEpisode,
    NewFact,
)
from sentinel_core.memory.recall import Recaller, RecallResult
from sentinel_core.memory.store import Store
from sentinel_core.settings import Settings

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}

BOOK = "マスターは機械学習の本を買った"
GOAL = "マスターは AI エンジニアを目指している"
CAT = "マスターは猫を飼っている"
# BOOK にだけ当たる発言(キーワード検索。GOAL・CAT とは3文字の重なりが無い)
ASK = "機械学習の本を読みたい"


def _setup(tmp_path: Path) -> tuple[Store, LongTermStore, MemoryGraph]:
    store = Store(tmp_path / "t.db")
    return store, LongTermStore(store.path), MemoryGraph(store.path)


def _remember(
    store: Store,
    lt: LongTermStore,
    facts: Sequence[str | NewFact],
    *,
    character_id: str | None = "eva",
    episode: str | None = None,
    entities: Sequence[NewEntity] = (),
) -> None:
    sid = store.ensure_session(None, character_id)
    store.add_message(sid, "user", "話した", character_id=character_id)
    store.add_message(sid, "assistant", "はい", character_id=character_id)
    pending = lt.pending_messages(sid)
    ids = [m.id for m in pending]
    lt.save_extraction(
        session_id=sid,
        character_id=character_id,
        messages=pending,
        result=Extraction(
            episode=NewEpisode(episode, 0.5, ids) if episode else None,
            facts=[
                f if isinstance(f, NewFact) else NewFact("work", f, "fact", 0.8, 0.5, None, ids)
                for f in facts
            ],
            entities=list(entities),
        ),
        model="eva",
        started_at="2026-11-29T01:00:00Z",
        duration_ms=1,
    )


def _db(store: Store) -> sqlite3.Connection:
    c = sqlite3.connect(store.path)
    c.row_factory = sqlite3.Row
    return c


def _node(store: Store, label: str) -> str:
    with closing(_db(store)) as c:
        return str(c.execute("SELECT id FROM mem_nodes WHERE label=?", (label,)).fetchone()[0])


def _link(
    store: Store, src: str, dst: str, edge_type: str, origin: str = "confirmed", conf: float = 1.0
) -> str:
    with g.connect(store.path) as c:
        return g.add_edge(
            c,
            g.Batch("master"),
            _node(store, src),
            _node(store, dst),
            edge_type,
            origin=origin,
            confidence=conf,
        )


def _recall(lt: LongTermStore, query: str, char: str | None = "eva", **kw: Any) -> RecallResult:
    return asyncio.run(Recaller(lt, None, **kw).recall(query, char))


def _traced(result: RecallResult) -> dict[str, dict[str, Any]]:
    return {t["item_id"]: t for t in result.trace}


# --- 関係をたどる ---


def test_follows_one_relation_from_search_hit(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    _remember(store, lt, [BOOK, GOAL, CAT])
    edge = _link(store, BOOK, GOAL, "develops_into")

    result = _recall(lt, ASK)
    assert result.block is not None and GOAL in result.block and CAT not in result.block
    trace = _traced(result)
    book, goal = _node(store, BOOK), _node(store, GOAL)
    assert trace[book]["slot"] == "search" and trace[book]["score"] == 1.0
    assert trace[goal] == {
        "item_type": "fact",
        "item_id": goal,
        "slot": "related",
        "score": 1.0,
        "seed_id": book,
        "via_id": None,
        "edge_type": "develops_into",
        "edge_ids": [edge],
    }
    assert [t["item_id"] for t in result.trace] == result.ids  # 同じ順

    # 設定で切れる
    off = _recall(lt, ASK, follow_relations=False)
    assert off.block is not None and GOAL not in off.block
    assert _recall(lt, ASK, related_max=0).ids == off.ids


def test_inferred_edges_are_weak_and_rejected_edges_are_not_followed(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    _remember(store, lt, [BOOK, GOAL, CAT])
    edge = _link(store, BOOK, GOAL, "develops_into", origin="inferred", conf=0.7)

    # 推測の線: 1.0 × 推測の効き 0.5 × 確かさ 0.7 = 0.35
    trace = _traced(_recall(lt, ASK))
    assert trace[_node(store, GOAL)]["score"] == 0.35
    assert GOAL not in (_recall(lt, ASK, related_min_score=0.4).block or "")
    assert _node(store, GOAL) in _recall(lt, ASK, inferred_weight=1.0).ids

    # 「違う」と却下した線は通らない
    MemoryGraph(store.path).judge_edge(edge, False)
    assert _node(store, GOAL) not in _recall(lt, ASK).ids


def test_forgotten_neighbor_and_versions_are_not_followed(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _remember(store, lt, [BOOK, GOAL])
    _link(store, BOOK, GOAL, "develops_into")
    mg.set_status("fact", _node(store, GOAL), "forgotten")
    assert _recall(lt, ASK).ids == [_node(store, BOOK)]


def test_goes_through_shared_entity_and_reaches_entity_by_relation(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    ids: list[str] = []
    lunch = NewFact("relationship", "マスターは田中さんとランチした", "fact", 0.9, 0.5, None, ids)
    lunch.about = ["田中さん"]
    report = NewFact("work", "マスターは田中さんに資料を頼まれた", "fact", 0.9, 0.5, None, ids)
    report.about = ["田中さん"]
    _remember(
        store,
        lt,
        [lunch, report, BOOK],
        entities=[NewEntity("田中さん", "person"), NewEntity("AIエンジニアになる", "goal")],
    )
    _link(store, BOOK, "AIエンジニアになる", "develops_into")

    # 田中さん(もの)を経由して、同じ人の別の事実へ
    result = _recall(lt, "昨日のランチは楽しかった")
    tanaka = _node(store, "田中さん")
    t = _traced(result)[_node(store, report.content)]
    assert t["slot"] == "related" and t["via_id"] == tanaka and len(t["edge_ids"]) == 2
    assert t["score"] == 0.5  # 経由の効き 0.5(田中さんにつながる記憶は2つだけなので弱めない)
    assert "田中さん" not in [x["item_id"] for x in result.trace]  # 経由した「もの」自体は入れない

    # 関係の線の先にある「もの」(目標)は、名前を1行として入れる
    result = _recall(lt, ASK)
    assert result.block is not None and "目標「AIエンジニアになる」" in result.block
    assert _traced(result)[_node(store, "AIエンジニアになる")]["item_type"] == "entity"


def test_does_not_reach_other_characters_episodes(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    _remember(store, lt, [BOOK])
    _remember(store, lt, [], character_id="bob", episode="ボブと将棋を指した")
    _link(store, BOOK, "ボブと将棋を指した", "related_to")
    episode = _node(store, "ボブと将棋を指した")
    assert episode not in _recall(lt, ASK, "eva").ids
    assert episode in asyncio.run(Recaller(lt, None).recall(ASK, "bob", include_episodes=True)).ids
    # 汎用モード(出来事なし)でも入らない
    assert (
        episode
        not in asyncio.run(Recaller(lt, None).recall(ASK, "bob", include_episodes=False)).ids
    )


def test_related_count_is_capped(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    others = [f"マスターは目標{i}を持っている" for i in range(5)]
    _remember(store, lt, [BOOK, *others])
    for o in others:
        _link(store, BOOK, o, "develops_into")
    result = _recall(lt, ASK, related_max=2)
    assert sum(1 for t in result.trace if t["slot"] == "related") == 2


# --- 思い出す順番(リファクタリングで変わらないことを守る) ---


def test_recall_order_and_slots_are_stable(tmp_path: Path):
    """固定枠・検索・関係の先・キャラ自身・出来事が混ざったときの、入る順番と枠。

    思い出しの関数を分けたり直したりしても、この順番が変わらないことを確かめる(健康診断 M1)。
    """
    store, lt, _ = _setup(tmp_path)
    name = NewFact("profile", "マスターの名前は太郎", "fact", 0.9, 0.9, None, [])
    star = "エヴァは機械学習の本の話が好き"
    _remember(
        store,
        lt,
        [name, BOOK, GOAL, CAT, star],
        episode="マスターと機械学習の本について話した",
        entities=[NewEntity("AIエンジニアになる", "goal")],
    )
    with closing(_db(store)) as c, c:
        c.execute(
            "UPDATE facts SET subject='self', source_character_id='eva' WHERE content=?", (star,)
        )
    _link(store, BOOK, GOAL, "develops_into")
    _link(store, BOOK, "AIエンジニアになる", "part_of", origin="inferred", conf=0.8)

    result = _recall(lt, ASK)
    order = [(_label(store, t["item_id"]), t["slot"]) for t in result.trace]
    assert order == [
        ("マスターの名前は太郎", "fixed"),
        (BOOK, "search"),
        (GOAL, "related"),  # 確かめた線 1.0 × 1.0
        (CAT, "related"),  # 出来事(検索 0.968)→ その会話で出た事実(× 0.5)
        ("AIエンジニアになる", "related"),  # 推測の線 1.0 × 0.5 × 0.8 = 0.4
        # キャラ自身のこと、出来事は、点に関係なく事実の後ろ(文の節の順)
        (star, "search"),
        ("マスターと機械学習の本について話した", "search"),
    ]
    assert [t["item_id"] for t in result.trace] == result.ids
    block = result.block or ""
    # 節の順: マスターのこと → キャラ自身 → 出来事 → 使い方
    heads = ["## マスターについて", "## あなた自身", "## 以前の会話", "## 記憶の使い方"]
    assert [block.index(h) for h in heads] == sorted(block.index(h) for h in heads)
    assert "目標「AIエンジニアになる」" in block


def _label(store: Store, node_id: str) -> str:
    with closing(_db(store)) as c:
        return str(c.execute("SELECT label FROM mem_nodes WHERE id=?", (node_id,)).fetchone()[0])


# --- 参照履歴(返答ごとの記録と API) ---


class OneLineLLM:
    async def stream_chat(self, messages: Any, *, model: Any = None) -> AsyncIterator[str]:
        yield "かしこまりました。"

    async def is_reachable(self) -> bool:
        return True


def _chat(c: TestClient, content: str) -> None:
    with c.websocket_connect(f"/v1/stream?token={TOKEN}") as ws:
        c.post("/v1/chat", headers=H, json={"content": content})
        while ws.receive_json()["type"] not in ("message_done", "notice"):
            pass


def test_chat_records_trace_and_api_returns_paths(tmp_path: Path):
    settings = Settings.load(data_dir=tmp_path)
    root = settings.characters_dir / "eva"
    (root / "persona").mkdir(parents=True)
    (root / "character.yaml").write_text(
        "schema_version: 1\nid: eva\ndisplay_name: eva\n", encoding="utf-8"
    )
    store = Store(settings.db_path)
    lt = LongTermStore(store.path)
    store.set_state("character.active", "eva")
    _remember(store, lt, [BOOK, GOAL, CAT])
    edge = _link(store, BOOK, GOAL, "develops_into")
    book, goal = _node(store, BOOK), _node(store, GOAL)

    app = create_app(settings=settings, token=TOKEN, dev=True, llm=OneLineLLM(), embedder=None)
    with TestClient(app) as c:
        _chat(c, ASK)
        turns = c.get("/v1/memory/turns", headers=H).json()["turns"]
        assert turns[0]["query"] == ASK and turns[0]["reply"] == "かしこまりました。"
        assert turns[0]["traced"] and turns[0]["n_items"] == 2 and turns[0]["n_related"] == 1

        trace = c.get(f"/v1/memory/turns/{turns[0]['id']}", headers=H).json()
        by_id = {it["item_id"]: it for it in trace["items"]}
        assert by_id[goal]["slot"] == "related" and by_id[goal]["seed_label"] == BOOK
        assert by_id[goal]["label"] == GOAL and by_id[goal]["status"] == "active"
        assert trace["seeds"] == [book] and set(trace["nodes"]) == {book, goal}
        assert [e["id"] for e in trace["edges"]] == [edge]
        assert c.get("/v1/memory/turns/nope", headers=H).status_code == 404

        # 種を完全に削除すると: その記憶の行は消え、たどった先の行は種への参照だけ外れる
        r = c.delete(f"/v1/memory/items/fact/{book}?confirm=yes", headers=H)
        assert r.status_code == 200
        trace = c.get(f"/v1/memory/turns/{turns[0]['id']}", headers=H).json()
        assert [it["item_id"] for it in trace["items"]] == [goal]
        assert trace["items"][0]["seed_id"] is None and trace["items"][0]["edge_ids"] == []


def test_old_turns_without_trace_fall_back_to_recalled_ids(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _remember(store, lt, [BOOK])
    book = _node(store, BOOK)
    sid = store.ensure_session(None, "eva")
    store.add_turn_log(
        session_id=sid,
        message_id=None,
        character_id="eva",
        model="eva",
        persona_hash=None,
        prompt_version="2026-11-29.1",
        recalled_ids=[book, "gone"],
        started_at="2026-11-29T01:00:00Z",
        first_token_ms=None,
        total_ms=1,
        prompt_tokens_est=1,
        prompt_tokens=None,
        completion_tokens=None,
        error=None,
    )
    [turn] = mg.recall_turns()
    assert not turn["traced"] and turn["n_items"] == 2 and turn["query"] is None
    trace = mg.recall_trace(turn["id"])
    assert [(it["slot"], it["status"]) for it in trace["items"]] == [
        ("unknown", "active"),
        ("unknown", "deleted"),
    ]
    assert trace["items"][0]["item_type"] == "fact"


def test_rebuild_clears_traces(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    _remember(store, lt, [BOOK])
    sid = store.ensure_session(None, "eva")
    store.add_turn_log(
        session_id=sid,
        message_id=None,
        character_id="eva",
        model="eva",
        persona_hash=None,
        prompt_version="x",
        recalled_ids=[_node(store, BOOK)],
        started_at="2026-11-29T01:00:00Z",
        first_token_ms=None,
        total_ms=1,
        prompt_tokens_est=1,
        prompt_tokens=None,
        completion_tokens=None,
        error=None,
        traces=[{"item_type": "fact", "item_id": _node(store, BOOK), "slot": "search"}],
    )
    assert lt.reset_derived()["recall_traces"] == 1
    with closing(_db(store)) as c:
        assert c.execute("SELECT COUNT(*) FROM recall_traces").fetchone()[0] == 0
        assert json.loads(c.execute("SELECT recalled_ids FROM turn_logs").fetchone()[0])


def test_mentions_go_from_episode_to_fact_only(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    _remember(store, lt, [BOOK], episode="将棋の大会に出た話をした")
    episode, book = _node(store, "将棋の大会に出た話をした"), _node(store, BOOK)
    # 事実から、それが出た会話(出来事)へは戻らない(会話はほかの話題も含むため)
    assert episode not in _recall(lt, ASK).ids
    # 出来事から、その会話で出た事実へは進む
    t = _traced(_recall(lt, "将棋の大会"))[book]
    assert t["slot"] == "related" and t["edge_type"] == "mentions" and t["seed_id"] == episode


def test_time_order_is_not_followed(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    _remember(store, lt, [], episode="将棋の大会に出た話をした")
    _remember(store, lt, [], episode="晩ごはんの献立を相談した")  # 時間の順の線でつながる
    assert _node(store, "晩ごはんの献立を相談した") not in _recall(lt, "将棋の大会").ids
