"""記憶のグラフの土台(記憶のグラフ化 設計書 v0.1 の段階1)の検査。

- DB 版7: 今ある事実・出来事からノードを作り、置き換えの鎖を supersedes の線にする
- 事実・出来事とノードが、どの書き込みのあとでも食い違わない
- 画面での直し・固定・忘れる・確かめるは、変更の記録が残り、まとめて取り消せる
- 取り消しは後から入った別の変更を消さない。同じ列が後から変わっていたら断る
- AI の自動の変更(記憶づくり・重複のまとめ)も取り消せる
- 完全に削除は、古い版・原文・索引・履歴まで消し、中身の無い印だけ残す
"""

from __future__ import annotations

import asyncio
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
from sentinel_core.db import migrations as migrations_mod
from sentinel_core.memory.graph import ConflictError, GraphError, MemoryGraph
from sentinel_core.memory.graph.views import SORTS
from sentinel_core.memory.longterm import (
    Correction,
    Extraction,
    LongTermStore,
    NewEpisode,
    NewFact,
)
from sentinel_core.memory.scheduler import MemoryScheduler
from sentinel_core.settings import Settings

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}


def _setup(tmp_path: Path) -> tuple[Store, LongTermStore, MemoryGraph]:
    store = Store(tmp_path / "t.db")
    return store, LongTermStore(store.path), MemoryGraph(store.path)


def _fact(content: str, **kw: Any) -> NewFact:
    base: dict[str, Any] = {
        "category": "preference",
        "content": content,
        "kind": "fact",
        "confidence": 0.8,
        "importance": 0.5,
        "expires_at": None,
        "source_message_ids": [],
    }
    base.update(kw)
    return NewFact(**base)


def _remember(
    store: Store,
    lt: LongTermStore,
    facts: list[NewFact],
    episode: str | None = None,
    corrections: Sequence[Correction] = (),
    char: str | None = "eva",
) -> list[str]:
    """会話を1つ作り、その記憶を保存する。その会話の発言 ID を返す。

    事実の出典(source_message_ids)が空なら、その会話の発言にする。
    """
    sid = store.ensure_session(None, char)
    store.add_message(sid, "user", "話した", character_id=char)
    store.add_message(sid, "assistant", "はい", character_id=char)
    pending = lt.pending_messages(sid)
    ids = [m.id for m in pending]
    for f in facts:
        f.source_message_ids = f.source_message_ids or ids
    lt.save_extraction(
        session_id=sid,
        character_id=char,
        messages=pending,
        result=Extraction(
            episode=NewEpisode(episode, 0.5, ids) if episode else None,
            facts=facts,
            corrections=list(corrections),
        ),
        model="eva",
        started_at="2026-11-29T01:00:00Z",
        duration_ms=1,
    )
    return ids


def _db(store: Store) -> sqlite3.Connection:
    c = sqlite3.connect(store.path)
    c.row_factory = sqlite3.Row
    return c


def _fact_id(store: Store, content: str) -> str:
    with closing(_db(store)) as c:
        return str(c.execute("SELECT id FROM facts WHERE content=?", (content,)).fetchone()[0])


def _row(store: Store, table: str, item_id: str) -> dict[str, Any] | None:
    with closing(_db(store)) as c:
        r = c.execute(f"SELECT * FROM {table} WHERE id=?", (item_id,)).fetchone()
    return None if r is None else dict(r)


def _assert_synced(store: Store) -> None:
    """事実・出来事とノードが、1対1で同じ中身になっている。"""
    with closing(_db(store)) as c:
        items = {
            r["id"]: (r["kind"], r["label"], r["status"], r["importance"])
            for r in c.execute(
                "SELECT id, 'fact' AS kind, content AS label, status, importance FROM facts "
                "UNION ALL SELECT id, 'episode', summary, status, importance FROM episodes"
            )
        }
        nodes = {
            r["id"]: (r["kind"], r["label"], r["status"], r["importance"])
            for r in c.execute("SELECT * FROM mem_nodes WHERE kind IN ('fact','episode')")
        }
        # キーワード検索の索引も、今の文と1対1
        fts = {r["item_id"]: r["text"] for r in c.execute("SELECT item_id, text FROM memory_fts")}
    assert nodes == items
    assert fts == {k: v[1] for k, v in items.items()}


def _origin(store: Store, item_id: str) -> str:
    row = _row(store, "mem_nodes", item_id)
    assert row is not None
    return str(row["origin"])


# --- DB 版7 ---


def test_v7_builds_nodes_and_supersedes_edges_from_existing_memory(tmp_path: Path, monkeypatch):
    db = tmp_path / "t.db"
    monkeypatch.setattr(migrations_mod, "MIGRATIONS", migrations_mod.MIGRATIONS[:6])
    monkeypatch.setattr(migrations_mod, "SCHEMA_VERSION", 6)
    old = Store(db)
    lt = LongTermStore(db)
    # 版6のころの書き方を再現する(ノードの表はまだ無い)
    with closing(sqlite3.connect(db)) as c, c:
        for fid, content, kind, status, by in (
            ("f1", "マスターは猫を飼っている", "fact", "superseded", "f2"),
            ("f2", "マスターは猫を2匹飼っている", "fact", "active", None),
            ("f3", "マスターは甘い物が好きらしい", "inference", "active", None),
        ):
            c.execute(
                "INSERT INTO facts(id,category,content,kind,status,superseded_by,created_at,"
                "updated_at) VALUES(?,?,?,?,?,?,'2026-11-01T00:00:00Z','2026-11-01T00:00:00Z')",
                (fid, "other", content, kind, status, by),
            )
        c.execute(
            "INSERT INTO episodes(id,character_id,session_id,started_at,ended_at,summary,"
            "created_at) VALUES('e1','eva','s1','2026-11-01T00:00:00Z','2026-11-01T00:10:00Z',"
            "'猫の話をした','2026-11-01T00:10:00Z')"
        )
    del old, lt
    monkeypatch.undo()

    store = Store(db)  # 版7を当てる
    assert store.schema_version == migrations_mod.SCHEMA_VERSION
    assert (tmp_path / "t.db.bak-v6").exists()  # 上げる前の複製
    assert _origin(store, "f1") == "extracted"
    assert _origin(store, "f3") == "inferred"  # 推測の事実は inferred
    assert _row(store, "mem_nodes", "e1")["valid_from"] == "2026-11-01T00:00:00Z"  # type: ignore[index]
    with closing(_db(store)) as c:
        edges = [dict(r) for r in c.execute("SELECT src, dst, type FROM mem_edges")]
    assert edges == [{"src": "f2", "dst": "f1", "type": "supersedes"}]  # 新しい版 → 古い版


# --- 書き込みとノードがそろう ---


def test_extraction_creates_nodes_and_one_undoable_batch(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, [_fact("マスターは猫を飼っている")], "猫の話をした")
    _assert_synced(store)
    [batch] = g.changes()
    assert batch["actor"] == "extractor"
    # 事実・出来事を作り、出来事 → 事実の線(mentions)を張る
    assert {c["action"] for c in batch["changes"]} == {"create", "link"}

    # 記憶づくり1回分をまとめて取り消せる(AI の変更も元に戻せる)
    g.undo(batch["batch_id"])
    assert lt.list_facts() == [] and lt.list_episodes() == []
    _assert_synced(store)


def test_conversation_correction_links_versions_and_can_be_undone(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, [_fact("マスターは猫を飼っている")])
    old = _fact_id(store, "マスターは猫を飼っている")
    _remember(store, lt, [], corrections=[Correction(old, "replace", "マスターは犬を飼っている")])
    new = _fact_id(store, "マスターは犬を飼っている")
    assert _origin(store, new) == "stated"
    _assert_synced(store)
    detail = g.get_item("fact", new)
    [edge] = detail["edges"]
    assert (edge["src"], edge["dst"], edge["type"], edge["origin"]) == (
        new,
        old,
        "supersedes",
        "stated",  # 会話での訂正 = 本人が言った
    )

    g.undo(g.changes()[0]["batch_id"])  # 訂正を取り消す
    assert _row(store, "facts", old)["status"] == "active"  # type: ignore[index]
    assert _row(store, "facts", new) is None
    assert g.get_item("fact", old)["edges"] == []
    _assert_synced(store)


# --- 画面で直す・元に戻す ---


def test_editing_text_makes_a_confirmed_new_version_and_undo_restores(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, [_fact("マスターはコーヒーが苦手", importance=0.7)])
    old = _fact_id(store, "マスターはコーヒーが苦手")
    g.edit("fact", old, {"pinned": 1})
    res = g.edit("fact", old, {"content": "マスターはブラックコーヒーだけ苦手"})
    new = res["item_id"]
    assert new != old  # 上書きしない
    new_row = _row(store, "facts", new)
    assert new_row is not None
    assert (new_row["pinned"], new_row["importance"], new_row["confidence"]) == (1, 0.7, 1.0)
    assert _row(store, "facts", old)["status"] == "superseded"  # type: ignore[index]
    assert _origin(store, new) == "confirmed"
    _assert_synced(store)

    g.undo(res["batch_id"])
    assert _row(store, "facts", new) is None
    assert _row(store, "facts", old)["status"] == "active"  # type: ignore[index]
    assert _row(store, "facts", old)["pinned"] == 1  # type: ignore[index]  # 固定は別の操作
    _assert_synced(store)


def test_undo_keeps_later_changes_to_other_fields(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, [_fact("マスターは猫を飼っている", confidence=0.6)])
    fid = _fact_id(store, "マスターは猫を飼っている")
    pin = g.edit("fact", fid, {"pinned": 1})
    # そのあと記憶づくりが同じ事実を「再確認」して確かさが上がる
    _remember(store, lt, [_fact("マスターは猫を飼っている", confidence=0.9)])
    assert _row(store, "facts", fid)["confidence"] == 0.9  # type: ignore[index]

    g.undo(pin["batch_id"])  # 固定だけを戻す。後から上がった確かさは消さない
    row = _row(store, "facts", fid)
    assert row is not None and (row["pinned"], row["confidence"]) == (0, 0.9)


def test_undo_refuses_when_the_same_field_changed_later(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, [_fact("マスターは猫を飼っている")])
    fid = _fact_id(store, "マスターは猫を飼っている")
    first = g.edit("fact", fid, {"importance": 0.9})
    second = g.edit("fact", fid, {"importance": 0.2})
    with pytest.raises(ConflictError):
        g.undo(first["batch_id"])
    g.undo(second["batch_id"])  # 新しい方から順に戻せば戻せる
    g.undo(first["batch_id"])
    assert _row(store, "facts", fid)["importance"] == 0.5  # type: ignore[index]
    with pytest.raises(GraphError):
        g.undo(first["batch_id"])  # 2回は取り消せない


def test_forget_restore_and_confirm(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, [_fact("マスターは甘い物が好きらしい", kind="inference")], "甘い物の話")
    fid = _fact_id(store, "マスターは甘い物が好きらしい")
    eid = lt.list_episodes()[0]["id"]

    g.set_status("episode", eid, "forgotten")
    assert lt.list_episodes() == []  # 忘れたものは思い出さない
    g.set_status("episode", eid, "active")
    assert len(lt.list_episodes()) == 1

    res = g.confirm("fact", fid)
    row = _row(store, "facts", fid)
    assert row is not None and (row["kind"], row["confidence"]) == ("fact", 1.0)
    assert _origin(store, fid) == "confirmed"
    g.undo(res["batch_id"])
    assert _row(store, "facts", fid)["kind"] == "inference"  # type: ignore[index]
    assert _origin(store, fid) == "inferred"
    _assert_synced(store)


def test_edit_rules(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, [_fact("マスターは猫を飼っている")], "猫の話")
    fid = _fact_id(store, "マスターは猫を飼っている")
    eid = lt.list_episodes()[0]["id"]
    with pytest.raises(GraphError):
        g.edit("episode", eid, {"category": "work"})  # 出来事に分類は無い
    res = g.edit("episode", eid, {"summary": "飼い猫の話をした"})
    assert res["item_id"] == eid  # 出来事はその場で直す(変更前は履歴に残る)
    assert _origin(store, eid) == "confirmed"
    assert lt.search_keyword("飼い猫", "eva")  # 索引も新しい文になる
    g.set_status("fact", fid, "forgotten")
    with pytest.raises(GraphError):
        g.edit("fact", fid, {"content": "別の文"})  # 忘れたものは先に戻す
    _assert_synced(store)


# --- 重複のまとめ ---


class TopicEmbedder:
    """「猫」が入っていれば同じ向き。言い換えの重複を作るための偽物。"""

    model = "fake-embed"

    async def embed(
        self, texts: Sequence[str], *, query: bool = False, timeout: float | None = None
    ) -> list[list[float]]:
        return [[1.0 if "猫" in t else 0.0, 0.01] for t in texts]


def _index(store: Store, lt: LongTermStore) -> tuple[int, int]:
    sched = MemoryScheduler(
        lt,
        object(),  # type: ignore[arg-type]  # LLM は使わない
        CharacterRegistry(store.path.parent / "characters"),
        "base",
        startup_delay_seconds=-1,
        embedder=TopicEmbedder(),
    )
    return asyncio.run(sched.index_embeddings())


def test_dedup_merge_is_recorded_and_undoable_but_skips_confirmed(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, [_fact("マスターは猫を飼っている")])
    _index(store, lt)
    _remember(store, lt, [_fact("マスターの家には猫がいる")])
    assert _index(store, lt) == (0, 1)  # 言い換えとしてまとめた
    dup = _fact_id(store, "マスターの家には猫がいる")
    merge = g.changes(actor="dedup")[0]
    assert "距離" in merge["reason"]
    g.undo(merge["batch_id"])
    assert _row(store, "facts", dup)["status"] == "active"  # type: ignore[index]
    _assert_synced(store)

    # マスターが直した事実は、似ていても自動でまとめない
    res = g.edit("fact", dup, {"content": "マスターの実家には猫がいる"})
    assert _index(store, lt)[1] == 0
    assert _row(store, "facts", res["item_id"])["status"] == "active"  # type: ignore[index]


# --- 完全に削除 ---


def test_purge_removes_versions_messages_index_and_history(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    msgs = _remember(store, lt, [_fact("マスターの住所は東京")], "住所の話をした")
    old = _fact_id(store, "マスターの住所は東京")
    new = g.edit("fact", old, {"content": "マスターの住所は東京の港区"})["item_id"]
    eid = lt.list_episodes()[0]["id"]

    preview = g.purge_preview("fact", new)
    assert {i["item_id"] for i in preview["items"]} == {old, new}  # 古い版も一緒に
    assert preview["messages"] == 2
    assert [i["item_id"] for i in preview["related"]] == [eid]  # 同じ原文の出来事

    done = g.purge("fact", new)
    # 線は、版のつながりと、出来事 → 事実(mentions)
    assert done == {"items": 2, "messages": 2, "edges": 2}
    with closing(_db(store)) as c:
        for table, col in (
            ("facts", "id"),
            ("mem_nodes", "id"),
            ("memory_fts", "item_id"),
            ("mem_revisions", "item_id"),
        ):
            assert (
                c.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE {col} IN (?,?)", (old, new)
                ).fetchone()[0]
                == 0
            )
        assert c.execute("SELECT COUNT(*) FROM mem_edges").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM messages WHERE id IN (?,?)", msgs).fetchone()[0] == 0
        marks = [dict(r) for r in c.execute("SELECT item_type, item_id FROM mem_deletions")]
        # 印には文を残さない(種類と ID と日時だけの表)
        cols = [r[1] for r in c.execute("PRAGMA table_info(mem_deletions)")]
    assert {m["item_id"] for m in marks} == {old, new}
    assert "content" not in cols and "text" not in cols
    assert _row(store, "episodes", eid) is not None  # 一緒に消すと選ばなければ残る
    _assert_synced(store)


def test_purge_with_related_also_removes_memories_from_same_messages(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, [_fact("マスターの住所は東京")], "住所の話をした")
    _remember(store, lt, [_fact("マスターは猫を飼っている")], "猫の話をした")
    fid = _fact_id(store, "マスターの住所は東京")
    g.purge("fact", fid, with_related=True)
    assert [e["summary"] for e in lt.list_episodes()] == ["猫の話をした"]
    assert [f["content"] for f in lt.list_facts()] == ["マスターは猫を飼っている"]
    _assert_synced(store)


# --- 突き合わせ ---


def test_reconcile_repairs_nodes_after_direct_db_edits(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, [_fact("マスターは猫を飼っている")])
    fid = _fact_id(store, "マスターは猫を飼っている")
    with closing(sqlite3.connect(store.path)) as c, c:
        c.execute("UPDATE facts SET status='forgotten' WHERE id=?", (fid,))  # 係を通さない
        c.execute(
            "INSERT INTO mem_nodes(id,kind,label,created_at,updated_at) "
            "VALUES('ghost','fact','消えた事実','x','x')"
        )
    assert g.reconcile() == {"fixed": 1, "removed": 1}
    _assert_synced(store)
    assert g.reconcile() == {"fixed": 0, "removed": 0}


# --- API ---


class SilentLLM:
    async def stream_chat(self, messages, *, model=None):  # type: ignore[no-untyped-def]
        yield "はい"

    async def is_reachable(self) -> bool:
        return True


def _client(tmp_path: Path) -> tuple[TestClient, Store, LongTermStore]:
    settings = Settings.load(data_dir=tmp_path)
    store = Store(settings.db_path)
    lt = LongTermStore(store.path)
    app = create_app(settings=settings, token=TOKEN, dev=True, llm=SilentLLM())
    return TestClient(app), store, lt


def test_api_list_edit_undo_and_validation(tmp_path: Path):
    client, store, lt = _client(tmp_path)
    _remember(store, lt, [_fact("マスターは猫を飼っている")])
    fid = _fact_id(store, "マスターは猫を飼っている")
    with client as c:
        items = c.get("/v1/memory/items?type=fact", headers=H).json()
        assert [i["origin"] for i in items["items"]] == ["extracted"]
        assert "preference" in items["categories"]

        assert (
            c.patch(f"/v1/memory/items/fact/{fid}", headers=H, json={"content": " "}).status_code
            == 422
        )
        assert (
            c.patch(f"/v1/memory/items/fact/{fid}", headers=H, json={"category": "x"}).status_code
            == 422
        )
        assert c.patch(f"/v1/memory/items/fact/{fid}", headers=H, json={}).status_code == 400
        assert (
            c.patch("/v1/memory/items/fact/nope", headers=H, json={"pinned": True}).status_code
            == 404
        )

        r = c.patch(
            f"/v1/memory/items/fact/{fid}",
            headers=H,
            json={"pinned": True, "expires_at": "2026-12-31"},
        )
        assert r.status_code == 200
        row = _row(store, "facts", fid)
        assert row is not None and (row["pinned"], row["expires_at"]) == (1, "2026-12-31")
        # null で期限を消せる
        c.patch(f"/v1/memory/items/fact/{fid}", headers=H, json={"expires_at": None})
        assert _row(store, "facts", fid)["expires_at"] is None  # type: ignore[index]

        changes = c.get("/v1/memory/changes", headers=H).json()["changes"]
        assert [ch["actor"] for ch in changes] == ["master", "master", "extractor"]
        assert (
            c.post(f"/v1/memory/changes/{changes[0]['batch_id']}/undo", headers=H).status_code
            == 200
        )
        assert (
            c.post(f"/v1/memory/changes/{changes[0]['batch_id']}/undo", headers=H).status_code
            == 400
        )

        assert c.post(f"/v1/memory/items/fact/{fid}/forget", headers=H).status_code == 200
        assert c.get("/v1/memory/items?type=fact&status=forgotten", headers=H).json()["items"]
        detail = c.get(f"/v1/memory/items/fact/{fid}", headers=H).json()
        assert [h["action"] for h in detail["history"]][-1] == "forget"


def test_list_items_sorts_before_limit(tmp_path: Path):
    """並べてから件数で切る。いつからが分からない事実は、どちら向きでも最後。"""
    store, lt, g = _setup(tmp_path)
    _remember(
        store,
        lt,
        [
            _fact("A", importance=0.2, category="health"),
            _fact("B", importance=0.9, category="other"),
            _fact("C", importance=0.5, category="profile"),
        ],
    )
    # 日付を決め打ちにする(テストの中では、どれも同じ秒に保存されるため)
    with closing(sqlite3.connect(store.path)) as c, c:
        for content, created, updated, valid_from in [
            ("A", "2026-01-01", "2026-03-03", "2020-01-01"),
            ("B", "2026-01-02", "2026-03-01", None),
            ("C", "2026-01-03", "2026-03-02", "2024-01-01"),
        ]:
            c.execute(
                "UPDATE facts SET created_at=?, updated_at=?, valid_from=? WHERE content=?",
                (created, updated, valid_from, content),
            )

    def order(sort: str | None, desc: bool = True, limit: int = 500) -> str:
        rows = g.list_items("fact", limit=limit, sort=sort, desc=desc)
        return "".join(r["content"] for r in rows)

    assert order(None) == order("created") == "CBA"
    assert order("created", desc=False) == "ABC"
    assert order("updated") == "ACB"
    assert order("importance") == "BCA"
    assert order("importance", desc=False) == "ACB"
    # 分類は英語の名前の順ではなく、画面の選択肢の順(profile … health … other)
    assert order("category", desc=False) == "CAB"
    assert order("valid_from") == "CAB"
    assert order("valid_from", desc=False) == "ACB"
    # 1件だけ頼んでも、いちばん古いものが届く(新しい方から切ったあとで並べない)
    assert order("created", desc=False, limit=1) == "A"
    # その種類に無い項目は断る
    with pytest.raises(GraphError):
        order("name")


def test_api_list_sort_and_rejects_unknown(tmp_path: Path):
    client, store, lt = _client(tmp_path)
    _remember(store, lt, [_fact("低い", importance=0.1), _fact("高い", importance=0.9)], "会話")
    with client as c:
        url = "/v1/memory/items?type=fact&sort=importance"
        assert [i["content"] for i in c.get(url, headers=H).json()["items"]] == ["高い", "低い"]
        items = c.get(f"{url}&order=asc", headers=H).json()["items"]
        assert [i["content"] for i in items] == ["低い", "高い"]
        for kind in ("episode", "entity"):  # どの種類でも並べ替えの SQL が通る
            for sort in SORTS[kind]:
                r = c.get(f"/v1/memory/items?type={kind}&sort={sort}&order=asc", headers=H)
                assert r.status_code == 200
        bad = c.get("/v1/memory/items?type=fact&sort=1;DROP", headers=H)
        assert bad.status_code == 400
        assert c.get(f"{url}&order=up", headers=H).status_code == 422


def test_api_purge_needs_confirm_and_problems_lists_errors(tmp_path: Path):
    client, store, lt = _client(tmp_path)
    _remember(store, lt, [_fact("マスターの住所は東京")])
    fid = _fact_id(store, "マスターの住所は東京")
    sid = store.ensure_session(None, "eva")
    store.add_turn_log(
        session_id=sid,
        message_id=None,
        character_id="eva",
        model="eva",
        persona_hash=None,
        prompt_version="x",
        recalled_ids=[],
        started_at="2026-11-29T01:00:00Z",
        first_token_ms=None,
        total_ms=5,
        prompt_tokens_est=0,
        prompt_tokens=None,
        completion_tokens=None,
        error="LLM に接続できません",
    )
    lt.record_job(
        session_id=sid,
        character_id="eva",
        from_rowid=1,
        to_rowid=2,
        status="failed",
        model="eva",
        started_at="2026-11-29T01:00:00Z",
        duration_ms=1,
        error="JSON が読めません",
    )
    with client as c:
        preview = c.get(f"/v1/memory/items/fact/{fid}/purge", headers=H).json()
        assert preview["messages"] == 2
        assert c.delete(f"/v1/memory/items/fact/{fid}", headers=H).status_code == 400
        r = c.delete(f"/v1/memory/items/fact/{fid}?confirm=yes", headers=H)
        assert r.json()["deleted"]["items"] == 1
        assert c.get(f"/v1/memory/items/fact/{fid}", headers=H).status_code == 404

        problems = c.get("/v1/problems", headers=H).json()
        assert [t["error"] for t in problems["turns"]] == ["LLM に接続できません"]
        assert [j["error"] for j in problems["memory_jobs"]] == ["JSON が読めません"]


# --- 段階2: LLM を使わない線とグラフの API ---


def _edges(store: Store, edge_type: str) -> set[tuple[str, str]]:
    with closing(_db(store)) as c:
        return {
            (r["src"], r["dst"])
            for r in c.execute("SELECT src, dst FROM mem_edges WHERE type=?", (edge_type,))
        }


def test_extraction_links_time_order_and_mentioned_facts(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, [_fact("マスターは猫を飼っている")], "猫の話をした")
    _remember(store, lt, [_fact("マスターは猫を飼っている")], "また猫の話をした")  # 再確認
    _remember(store, lt, [_fact("マスターは犬も好き")], "別のキャラと話した", char="other")
    eps = {e["summary"]: e["id"] for e in lt.list_episodes()}
    cat = _fact_id(store, "マスターは猫を飼っている")
    # 時間の順は、同じキャラの出来事どうしだけ
    assert _edges(store, "precedes") == {(eps["猫の話をした"], eps["また猫の話をした"])}
    # 出来事 → 出てきた事実。再確認した事実も、その会話の出来事とつながる
    assert {(eps["猫の話をした"], cat), (eps["また猫の話をした"], cat)} <= _edges(store, "mentions")


def test_backfill_links_old_memories_once(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, [_fact("マスターは猫を飼っている")], "猫の話をした")
    _remember(store, lt, [], "仕事の話をした")
    with closing(sqlite3.connect(store.path)) as c, c:
        c.execute("DELETE FROM mem_edges")  # 段階2より前の DB を再現する
    assert g.backfill_links() == 2  # 時間の順1本 + 出来事 → 事実1本
    assert g.backfill_links() == 0  # 2回目は何もしない
    assert len(_edges(store, "precedes")) == 1 and len(_edges(store, "mentions")) == 1


class NearEmbedder:
    """「猫」の文どうしは少し離れた近さ(まとめるほどではない)、「仕事」は遠い。"""

    model = "near-embed"

    async def embed(
        self, texts: Sequence[str], *, query: bool = False, timeout: float | None = None
    ) -> list[list[float]]:
        out = []
        for t in texts:
            if "猫" in t:
                out.append([1.0, 0.6 if "カフェ" in t else 0.0, 0.0])
            else:
                out.append([0.0, 0.0, 1.0])
        return out


def _index_near(store: Store, lt: LongTermStore, **kw: Any) -> tuple[int, int]:
    sched = MemoryScheduler(
        lt,
        object(),  # type: ignore[arg-type]  # LLM は使わない
        CharacterRegistry(store.path.parent / "characters"),
        "base",
        startup_delay_seconds=-1,
        embedder=NearEmbedder(),
        **kw,
    )
    return asyncio.run(sched.index_embeddings())


def test_similar_memories_are_linked_once_per_model(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, [_fact("マスターは猫を飼っている")])
    _remember(store, lt, [_fact("マスターは猫カフェによく行く"), _fact("マスターは SE")])
    assert _index_near(store, lt) == (3, 0)  # 距離 0.14 はまとめない
    cat = _fact_id(store, "マスターは猫を飼っている")
    cafe = _fact_id(store, "マスターは猫カフェによく行く")
    assert _edges(store, "similar_to") in ({(cat, cafe)}, {(cafe, cat)})
    with closing(_db(store)) as c:
        conf = c.execute("SELECT confidence FROM mem_edges WHERE type='similar_to'").fetchone()[0]
    assert 0.8 < conf < 0.9  # 1 - 距離
    _index_near(store, lt)  # もう一度動かしても増えない(探し終えた印)
    assert len(_edges(store, "similar_to")) == 1

    # 0 なら張らない
    (tmp_path / "b").mkdir()
    store2, lt2, _ = _setup(tmp_path / "b")
    _remember(
        store2, lt2, [_fact("マスターは猫を飼っている"), _fact("マスターは猫カフェによく行く")]
    )
    _index_near(store2, lt2, similar_max_distance=0)
    assert _edges(store2, "similar_to") == set()


def test_graph_returns_top_nodes_and_edges_between_them(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, [_fact("マスターは猫を飼っている", importance=0.9)], "猫の話をした")
    _remember(store, lt, [_fact("マスターはコーヒーが苦手", importance=0.1)])
    fid = _fact_id(store, "マスターは猫を飼っている")
    g.set_status("fact", _fact_id(store, "マスターはコーヒーが苦手"), "forgotten")

    data = g.graph()
    assert data["total"] == 2  # 忘れた事実は入らない
    by_id = {n["id"]: n for n in data["nodes"]}
    assert by_id[fid]["degree"] == 1 and by_id[fid]["category"] == "preference"
    assert [(e["type"]) for e in data["edges"]] == ["mentions"]

    assert g.graph("all")["total"] == 3
    top = g.graph("active", limit=1)
    assert [n["id"] for n in top["nodes"]] == [fid]  # 重要度の高い順
    assert top["edges"] == []  # 相手が入っていない線は返さない


def test_graph_api(tmp_path: Path):
    client, store, lt = _client(tmp_path)
    _remember(store, lt, [_fact("マスターは猫を飼っている")], "猫の話をした")
    with client as c:
        r = c.get("/v1/graph", headers=H).json()
        assert {n["kind"] for n in r["nodes"]} == {"fact", "episode"}
        assert c.get("/v1/graph?status=x", headers=H).status_code == 400
