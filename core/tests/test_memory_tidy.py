"""記憶のグラフ 段階5(後半)の検査: しまい込み・弱い推測の見直し・話題のまとまり。

- しまい込み: 期限切れと、重要度が低く長く使っていない記憶を自動でしまう(固定・確かめたものは除く)。
  しまった記憶は固定枠・グラフから外れ、検索では弱く効く。返答に使う・また話に出ると戻る。
  整理係の操作として記録され、まとめて取り消せる
- 弱い推測の見直し: 確かさが低く、長く使われていない推測の線を提案にする(二度は出さない)。
  合っている / 違う / そのまま / 戻す
- 話題のまとまり: NetworkX で見つけ、新しいものにだけ LLM が名前を付ける。前回と同じなら
  名前と色を使い続ける。名前が無ければ、中心の「もの」の名前で代わりにする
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
from sentinel_core.memory import graph
from sentinel_core.memory.graph import GraphError, MemoryGraph
from sentinel_core.memory.longterm import (
    Extraction,
    LongTermStore,
    NewEntity,
    NewEpisode,
    NewFact,
)
from sentinel_core.memory.organizer import Organizer
from sentinel_core.memory.recall import Recaller
from sentinel_core.memory.store import Store, now_iso
from sentinel_core.memory.topics import parse_names
from sentinel_core.settings import Settings

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}
OLD = "2025-01-01T00:00:00Z"


class NamingLLM:
    """整理の LLM。話題の名前を聞かれたら、中身に合わせた名前を返す。聞かれた回数を数える。"""

    def __init__(self, broken: bool = False) -> None:
        self.broken = broken
        self.topic_calls = 0

    async def complete_json(self, messages: list[dict[str, str]], model: str | None = None) -> str:
        if "まとまり" not in messages[1]["content"]:
            return json.dumps({"results": []})  # 重複・食い違いの組: 何もなし
        self.topic_calls += 1
        if self.broken:
            return "名前は付けられません"
        blocks = messages[1]["content"].split("\n[")[1:]
        names = [
            {"topic": i, "name": "Python の勉強" if "Python" in b else "猫の世話"}
            for i, b in enumerate(blocks, start=1)
        ]
        return json.dumps({"names": names}, ensure_ascii=False)


def _setup(tmp_path: Path) -> tuple[Store, LongTermStore, MemoryGraph]:
    store = Store(tmp_path / "t.db")
    return store, LongTermStore(store.path), MemoryGraph(store.path)


def _remember(
    store: Store,
    lt: LongTermStore,
    facts: Sequence[str | NewFact] = (),
    entities: Sequence[NewEntity] = (),
    episode: str | None = None,
    importance: float = 0.5,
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
            episode=NewEpisode(episode, importance, ids) if episode else None,
            facts=[
                f
                if isinstance(f, NewFact)
                else NewFact("preference", f, "fact", 0.8, importance, None, ids)
                for f in facts
            ],
            entities=list(entities),
        ),
        model="eva",
        started_at="2026-11-29T01:00:00Z",
        duration_ms=1,
    )


def _organizer(store: Store, lt: LongTermStore, llm: Any = None, **kw: Any) -> Organizer:
    """埋め込みなし(重複・食い違いの組は探さない)の整理係。"""
    return Organizer(
        store.path,
        lt,
        llm or NamingLLM(),
        lock=asyncio.Lock(),
        embed_model=lambda: None,
        default_model="eva",
        **kw,
    )


def _id(store: Store, label: str) -> str:
    with closing(sqlite3.connect(store.path)) as c:
        return str(c.execute("SELECT id FROM mem_nodes WHERE label=?", (label,)).fetchone()[0])


def _node_status(store: Store, label: str) -> str:
    with closing(sqlite3.connect(store.path)) as c:
        return str(c.execute("SELECT status FROM mem_nodes WHERE label=?", (label,)).fetchone()[0])


def _sql(store: Store, sql: str, args: Sequence[Any] = ()) -> None:
    with closing(sqlite3.connect(store.path)) as c, c:
        c.execute(sql, args)


def _used(store: Store, item_type: str, item_id: str, edge_ids: Sequence[str] = ()) -> None:
    """返答に使ったことにする(参照履歴に1行)。"""
    sid = store.ensure_session(None, "eva")
    store.add_turn_log(
        session_id=sid,
        message_id=None,
        character_id="eva",
        model="eva",
        persona_hash=None,
        prompt_version="t",
        recalled_ids=[item_id],
        started_at=now_iso(),
        first_token_ms=None,
        total_ms=1,
        prompt_tokens_est=1,
        prompt_tokens=None,
        completion_tokens=None,
        error=None,
        traces=[
            {"item_type": item_type, "item_id": item_id, "slot": "search", "edge_ids": edge_ids}
        ],
    )


# --- しまい込み ---

EXPIRED = "マスターは1月に旅行する予定"
STALE = "マスターは昔ゲームをしていた"
FRESH = "マスターは最近ゲームを買った"
PINNED = "マスターは昔ピアノを習っていた"
CONFIRMED = "マスターは昔テニスをしていた"
USED = "マスターは昔将棋をしていた"
IMPORTANT = "マスターの誕生日は5月"
OLD_TALK = "あいさつだけした"


def _old_memories(store: Store, lt: LongTermStore, mg: MemoryGraph) -> None:
    trip = NewFact("plan", EXPIRED, "fact", 0.9, 0.6, "2026-01-10", [])
    _remember(store, lt, [trip, STALE, FRESH, PINNED, CONFIRMED, USED], importance=0.2)
    _remember(store, lt, [IMPORTANT], importance=0.9)
    _remember(store, lt, episode=OLD_TALK, importance=0.1)
    for text in (STALE, PINNED, CONFIRMED, USED, IMPORTANT):
        _sql(store, "UPDATE facts SET updated_at=? WHERE content=?", (OLD, text))
    _sql(store, "UPDATE episodes SET ended_at=? WHERE summary=?", (OLD, OLD_TALK))
    mg.edit("fact", _id(store, PINNED), {"pinned": 1})
    mg.confirm("fact", _id(store, CONFIRMED))
    _sql(store, "UPDATE facts SET updated_at=? WHERE content IN (?,?)", (OLD, PINNED, CONFIRMED))
    _used(store, "fact", _id(store, USED))


def test_archive_old_memories_automatically_and_undo(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _old_memories(store, lt, mg)
    org = _organizer(store, lt)
    picked = {(t, i, why) for t, i, why in org.archive_candidates()}
    assert picked == {
        ("fact", _id(store, EXPIRED), "expired"),
        ("fact", _id(store, STALE), "unused"),
        ("episode", _id(store, OLD_TALK), "unused"),
    }

    result = asyncio.run(org.run("manual"))
    assert result["counts"]["archived"] == 3
    for text in (EXPIRED, STALE, OLD_TALK):
        assert _node_status(store, text) == "archived"
    for text in (FRESH, PINNED, CONFIRMED, USED, IMPORTANT):
        assert _node_status(store, text) == "active"
    # 行の status は active のまま(検索では思い出す)。一覧は「しまった」で分けて見る
    fact = mg.get_item("fact", _id(store, STALE))["item"]
    assert fact["status"] == "active" and fact["archived_at"]
    assert {f["content"] for f in mg.list_items("fact", "archived")} == {EXPIRED, STALE}
    assert STALE not in {f["content"] for f in mg.list_items("fact", "active")}
    assert [e["summary"] for e in mg.list_items("episode", "archived")] == [OLD_TALK]
    # グラフ(使っている記憶)からも外れる
    labels = {n["label"] for n in mg.graph()["nodes"]}
    assert STALE not in labels and FRESH in labels
    assert mg.reconcile() == {"fixed": 0, "removed": 0}  # ノードとそろっている

    # 整理係の操作として記録され、まとめて取り消せる
    [change] = mg.changes(actor="organizer")
    assert "しまった" in change["reason"] and len(change["changes"]) == 3
    mg.undo(change["batch_id"])
    assert _node_status(store, STALE) == "active"
    # マスターが取り消した記憶は、次の回にまたしまうことはない
    assert asyncio.run(_organizer(store, lt).run("manual"))["counts"]["archived"] == 0


def test_archived_memories_in_recall_and_restore(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _remember(store, lt, ["マスターはコーヒーが好き"], importance=0.9)
    fid = _id(store, "マスターはコーヒーが好き")
    recaller = Recaller(lt, None)  # 埋め込みなし(キーワードだけ)

    async def recall(r: Recaller, q: str | None) -> list[dict[str, Any]]:
        return (await r.recall(q, "eva")).trace

    # 固定枠(重要度 0.8 以上)に入っていたものを、しまうと固定枠から外れる
    assert [t["slot"] for t in asyncio.run(recall(recaller, None))] == ["fixed"]
    mg.set_status("fact", fid, "archived")
    assert asyncio.run(recall(recaller, None)) == []
    # 話題がはっきり合えば、検索で思い出す(点は弱める)。0 なら思い出さない
    assert [t["slot"] for t in asyncio.run(recall(recaller, "コーヒーが好き"))] == ["search"]
    assert asyncio.run(recall(Recaller(lt, None, archived_weight=0), "コーヒーが好き")) == []

    # 返答に使ったら、次の整理で戻す
    _used(store, "fact", fid)
    counts = asyncio.run(_organizer(store, lt).run("manual"))["counts"]
    assert counts["restored"] == 1 and _node_status(store, "マスターはコーヒーが好き") == "active"

    # また話に出た(記憶づくりで再確認した)ときも戻す
    mg.set_status("fact", fid, "archived")
    _remember(store, lt, ["マスターはコーヒーが好き"])
    assert mg.get_item("fact", fid)["item"]["archived_at"] is None

    # しまえるのは使っている事実・出来事だけ
    mg.set_status("fact", fid, "forgotten")
    with pytest.raises(GraphError):
        mg.set_status("fact", fid, "archived")
    mg.set_status("fact", fid, "active")
    _remember(store, lt, entities=[NewEntity("田中さん", "person")])
    with pytest.raises(GraphError):
        mg.set_status("entity", _id(store, "田中さん"), "archived")


def test_archive_api(tmp_path: Path):
    settings = Settings.load(data_dir=tmp_path)
    store = Store(settings.db_path)
    lt = LongTermStore(store.path)
    _remember(store, lt, ["マスターは猫を飼っている"])
    fid = _id(store, "マスターは猫を飼っている")
    app = create_app(settings=settings, token=TOKEN, dev=True, llm=NamingLLM())
    with TestClient(app) as c:
        assert c.post(f"/v1/memory/items/fact/{fid}/archive", headers=H).status_code == 200
        r = c.get("/v1/memory/items?type=fact&status=archived", headers=H).json()
        assert [i["id"] for i in r["items"]] == [fid]
        assert c.post(f"/v1/memory/items/fact/{fid}/restore", headers=H).status_code == 200
        r = c.get("/v1/memory/items?type=fact&status=active", headers=H).json()
        assert [i["archived_at"] for i in r["items"]] == [None]


# --- 弱い推測の見直し ---


def _edges(store: Store, lt: LongTermStore) -> dict[str, str]:
    """推測の線を4本張る: 弱く古い / 弱く古いが使った / 強く古い / 弱く新しい。"""
    texts = [f"マスターは趣味{i}が好き" for i in range(5)]
    _remember(store, lt, texts)
    ids = [_id(store, t) for t in texts]
    out: dict[str, str] = {}
    batch = graph.Batch("inferrer", "検査")
    with graph.connect(store.path) as c:
        for name, dst, conf in (("weak", 1, 0.3), ("used", 2, 0.3), ("strong", 3, 0.7)):
            out[name] = graph.add_edge(
                c, batch, ids[0], ids[dst], "causes", origin="inferred", confidence=conf
            )
            c.execute("UPDATE mem_edges SET created_at=? WHERE id=?", (OLD, out[name]))
        out["new"] = graph.add_edge(
            c, batch, ids[0], ids[4], "related_to", origin="inferred", confidence=0.3
        )
    _used(store, "fact", ids[2], [out["used"]])
    out["src"], out["dst"] = texts[0], texts[1]
    return out


def test_weak_edges_become_review_proposals(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    e = _edges(store, lt)
    counts = asyncio.run(_organizer(store, lt).run("manual"))["counts"]
    assert counts["weak_edges"] == 1
    [p] = mg.proposals()
    assert p["kind"] == "weak_edge" and p["item_type"] == "edge" and p["a_id"] == e["weak"]
    assert p["edge"]["type"] == "causes" and p["a"]["text"] == e["src"]
    assert p["b"]["text"] == e["dst"] and "思い出しに使われていません" in p["reason"]

    with pytest.raises(GraphError):
        mg.decide_proposal(p["id"], "keep_a")  # 組の決め方は使えない
    # 違う → 線を外す(却下)。戻すと線も戻る
    mg.decide_proposal(p["id"], "remove")
    with graph.connect(store.path) as c:
        assert graph.snapshot(c, "edge", e["weak"])["status"] == "rejected"  # type: ignore[index]
    mg.reopen_proposal(p["id"])
    with graph.connect(store.path) as c:
        assert graph.snapshot(c, "edge", e["weak"])["status"] == "active"  # type: ignore[index]
    # 合っている → 確認済み
    mg.decide_proposal(p["id"], "confirm")
    with graph.connect(store.path) as c:
        row = graph.snapshot(c, "edge", e["weak"])
        assert row is not None and row["origin"] == "confirmed" and row["confidence"] == 1.0
    mg.reopen_proposal(p["id"])
    # そのまま残す → 何も変えず、もう提案しない
    mg.decide_proposal(p["id"], "reject")
    assert asyncio.run(_organizer(store, lt).run("manual"))["counts"]["weak_edges"] == 0

    # 端の記憶を完全に削除すると、提案も消える
    mg.purge("fact", _id(store, e["dst"]))
    assert mg.proposals("all") == []


# --- 話題のまとまり ---


def _two_topics(store: Store, lt: LongTermStore) -> None:
    py = [f"マスターは Python の{w}を学んでいる" for w in ("文法", "型", "テスト", "非同期")]
    cat = [f"マスターの猫は{w}が好き" for w in ("魚", "箱", "日なた", "毛布")]
    facts = []
    for texts, about in ((py, "Python"), (cat, "猫")):
        for t in texts:
            f = NewFact("preference", t, "fact", 0.8, 0.5, None, [])
            f.about = [about]
            facts.append(f)
    _remember(store, lt, facts, [NewEntity("Python", "concept"), NewEntity("猫", "concept")])


def test_topics_are_found_named_and_kept(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _two_topics(store, lt)
    llm = NamingLLM()
    counts = asyncio.run(_organizer(store, lt, llm).run("manual"))["counts"]
    assert counts["topics"] == 2 and llm.topic_calls == 1
    data = mg.graph()
    topics = {t["label"]: t for t in data["topics"]}
    assert set(topics) == {"Python の勉強", "猫の世話"}
    assert {t["color"] for t in topics.values()} == {0, 1}
    assert all(t["size"] == 5 for t in topics.values())  # もの1つ + 事実4つ
    by_node = {n["label"]: n["topic_id"] for n in data["nodes"]}
    assert by_node["Python"] == topics["Python の勉強"]["id"]
    assert by_node["マスターの猫は魚が好き"] == topics["猫の世話"]["id"]

    # 2回目: 同じまとまりなので、LLM に聞かずに名前・色・ID を使い続ける
    llm2 = NamingLLM()
    asyncio.run(_organizer(store, lt, llm2).run("manual"))
    assert llm2.topic_calls == 0
    assert {t["id"]: t["color"] for t in mg.graph()["topics"]} == {
        t["id"]: t["color"] for t in topics.values()
    }

    # 小さすぎるまとまりは話題にしない。作り直し(rebuild)で消える
    asyncio.run(_organizer(store, lt, topic_min_size=6).run("manual"))
    assert mg.graph()["topics"] == []
    asyncio.run(_organizer(store, lt).run("manual"))
    assert "mem_topics" in lt.reset_derived() and mg.graph()["topics"] == []


def test_topic_names_fall_back_without_llm(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _two_topics(store, lt)
    asyncio.run(_organizer(store, lt, NamingLLM(broken=True)).run("manual"))
    labels = {(t["label"], t["named_by"]) for t in mg.graph()["topics"]}
    assert labels == {("Pythonのまわり", "fallback"), ("猫のまわり", "fallback")}
    asyncio.run(_organizer(store, lt, topics_enabled=False).run("manual"))
    assert len(mg.graph()["topics"]) == 2  # 切ったときは前回のまま


def test_parse_names():
    text = """```json
    {"names": [{"topic": 1, "name": "「仕事の話」"}, {"topic": 2, "name": ""},
               {"topic": 7, "name": "範囲外"}, {"topic": 1, "name": "二度目"},
               {"topic": 3, "name": "とてもとてもとてもとても長い話題の名前"}]}```"""
    assert parse_names(text, 3) == {0: "仕事の話", 2: "とてもとてもとてもとても長い話題"}


def test_same_topic_names_are_numbered(tmp_path: Path):
    class SameName(NamingLLM):
        async def complete_json(self, messages: list[dict[str, str]], model: str | None = None):
            if "まとまり" not in messages[1]["content"]:
                return json.dumps({"results": []})
            names = [{"topic": i, "name": "趣味"} for i in (1, 2)]
            return json.dumps({"names": names}, ensure_ascii=False)

    store, lt, mg = _setup(tmp_path)
    _two_topics(store, lt)
    asyncio.run(_organizer(store, lt, SameName()).run("manual"))
    assert sorted(t["label"] for t in mg.graph()["topics"]) == ["趣味", "趣味(2)"]
