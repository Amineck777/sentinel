"""完全に削除: 中身(文)を残さないことが目的なので、履歴からも消す。取り消せない。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import suppress
from pathlib import Path
from typing import Any

from sentinel_core.db import json_str_list, new_id, now_iso
from sentinel_core.memory.graph.base import (
    _ENTITY_IN,
    TABLES,
    NotFoundError,
    _check_type,
    connect,
    item_text,
)
from sentinel_core.memory.graph.revisions import snapshot


class PurgeMixin:
    """MemoryGraph の一部。完全に削除(取り消せない)。"""

    _path: Path

    # --- 完全に削除 ---
    def purge_preview(
        self, item_type: str, item_id: str, with_related: bool = False
    ) -> dict[str, Any]:
        """完全に削除すると何が消えるか(消す前に画面で見せる)。"""
        with connect(self._path) as c:
            items, messages, related = _purge_plan(c, _check_type(item_type), item_id, with_related)
            return {
                "items": [_brief(c, t, i) for t, i in sorted(items)],
                "messages": len(messages),
                "related": [_brief(c, t, i) for t, i in sorted(related)],
            }

    def purge(self, item_type: str, item_id: str, with_related: bool = False) -> dict[str, int]:
        """完全に削除する(取り消せない)。

        消すもの: その記憶と、その古い版・新しい版、元になった会話の原文、検索の索引と埋め込み、
        つながり(エッジ)、変更の記録。with_related なら、同じ原文から作られたほかの記憶も消す。
        残すもの: 「いつ、どれを消したか」の印だけ(文は残さない)。
        mem_deletions が記憶の ID、mem_purged_messages が原文の ID。
        """
        with connect(self._path) as c:
            # 消した場所を 0 で上書きする(ファイルの空き領域に文が残らないように)
            c.execute("PRAGMA secure_delete=ON")
            items, messages, _ = _purge_plan(c, _check_type(item_type), item_id, with_related)
            edges: set[str] = set()
            for _, i in items:
                edges |= {
                    r[0] for r in c.execute("SELECT id FROM mem_edges WHERE src=? OR dst=?", (i, i))
                }
            now = now_iso()
            for t, i in items:
                c.execute(f"DELETE FROM {TABLES[t]} WHERE id=?", (i,))
                c.execute("DELETE FROM memory_fts WHERE item_id=?", (i,))
                c.execute("DELETE FROM memory_embeddings WHERE item_id=?", (i,))
                c.execute("DELETE FROM mem_nodes WHERE id=?", (i,))
                c.execute("DELETE FROM mem_aliases WHERE node_id=?", (i,))
                c.execute("DELETE FROM mem_revisions WHERE item_id=?", (i,))
                c.execute(
                    "INSERT INTO mem_deletions(id,item_type,item_id,n_messages,deleted_at) "
                    "VALUES(?,?,?,?,?)",
                    (new_id(), t, i, len(messages) if i == item_id else 0, now),
                )
            for e in edges:
                c.execute("DELETE FROM mem_edges WHERE id=?", (e,))
                c.execute("DELETE FROM mem_revisions WHERE item_id=?", (e,))
            _forget_traces(c, {i for _, i in items}, edges)
            for _, i in items:  # 消した記憶についての提案と、話題の印も消す(段階5)
                c.execute("DELETE FROM mem_proposals WHERE a_id=? OR b_id=?", (i, i))
                c.execute("DELETE FROM mem_topic_members WHERE node_id=?", (i,))
            for e in edges:  # 消した線の見直しの提案
                c.execute("DELETE FROM mem_proposals WHERE item_type='edge' AND a_id=?", (e,))
            for m in messages:
                c.execute("DELETE FROM messages WHERE id=?", (m,))
                # 古いバックアップに戻しても原文が生き返らないように、ID だけ控える(ADR 0131)
                c.execute(
                    "INSERT OR IGNORE INTO mem_purged_messages(message_id,deleted_at) VALUES(?,?)",
                    (m, now),
                )
            # キーワード検索の索引(FTS5)の中にも、消した文の断片が残らないようにする
            # (SQLite 3.44 より古いと使えない。そのときは索引の作り直しで消える)
            with suppress(sqlite3.OperationalError):
                c.execute("INSERT INTO memory_fts(memory_fts) VALUES('optimize')")
        return {"items": len(items), "messages": len(messages), "edges": len(edges)}


def _purge_plan(
    c: sqlite3.Connection, item_type: str, item_id: str, with_related: bool
) -> tuple[set[tuple[str, str]], set[str], set[tuple[str, str]]]:
    """(消す記憶, 消す原文の発言 ID, 同じ原文から作られたほかの記憶)。"""
    if snapshot(c, item_type, item_id) is None:
        raise NotFoundError("その記憶は見つかりません")
    items = _with_versions(c, {(item_type, item_id)})
    messages = _sources(c, items)
    related: set[tuple[str, str]] = set()
    if messages:
        for t, table in (("fact", "facts"), ("episode", "episodes")):
            for r in c.execute(f"SELECT id, source_message_ids FROM {table}"):
                if (t, r["id"]) not in items and messages & set(json_str_list(r[1])):
                    related.add((t, r["id"]))
        related = _with_versions(c, related) - items
    if with_related:
        items |= related
        messages |= _sources(c, related)
    items |= _orphans(c, items)
    existing = {
        r[0] for m in messages for r in c.execute("SELECT id FROM messages WHERE id=?", (m,))
    }
    return items, existing, related


def _forget_traces(c: sqlite3.Connection, ids: set[str], edges: set[str]) -> None:
    """完全に削除した記憶・線を、参照履歴からも外す。

    その記憶を入れた行は消す。種・経由した「もの」・通った線として出てくるだけの行は、
    記憶自体は使われたので残し、消したものへの参照だけを外す。
    """
    for i in ids:
        c.execute("DELETE FROM recall_traces WHERE item_id=?", (i,))
        c.execute("UPDATE recall_traces SET seed_id=NULL WHERE seed_id=?", (i,))
        c.execute("UPDATE recall_traces SET via_id=NULL WHERE via_id=?", (i,))
    for e in edges:
        for r in c.execute(
            "SELECT turn_id, position, edge_ids FROM recall_traces WHERE edge_ids LIKE ?",
            (f'%"{e}"%',),
        ).fetchall():
            kept = [x for x in json_str_list(r["edge_ids"]) if x != e]
            c.execute(
                "UPDATE recall_traces SET edge_ids=? WHERE turn_id=? AND position=?",
                (json.dumps(kept), r["turn_id"], r["position"]),
            )


def _orphans(c: sqlite3.Connection, items: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """消す記憶だけにつながっている「もの」(人物・概念など)。

    ものは会話から取り出した名前なので、元の記憶を完全に削除したら、ほかの記憶とつながらない
    ものも一緒に消す(名前が会話の断片として残らないように)。
    """
    ids = {i for _, i in items}
    out: set[tuple[str, str]] = set()
    for _, i in items:
        for r in c.execute(
            "SELECT n.id FROM mem_edges e JOIN mem_nodes n ON n.id = CASE WHEN e.src=? "
            f"THEN e.dst ELSE e.src END WHERE (e.src=? OR e.dst=?) AND n.kind IN ({_ENTITY_IN})",
            (i, i, i),
        ).fetchall():
            if r["id"] in ids:
                continue
            others = {
                x[0]
                for x in c.execute(
                    "SELECT CASE WHEN src=? THEN dst ELSE src END FROM mem_edges "
                    "WHERE src=? OR dst=?",
                    (r["id"], r["id"], r["id"]),
                )
            }
            if others <= ids:
                out.add(("entity", r["id"]))
    return out


def _with_versions(c: sqlite3.Connection, start: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """事実の古い版・新しい版(置き換えの鎖)も含めた集合。同じ中身が別の版に残らないように。"""
    out: set[tuple[str, str]] = set()
    queue = list(start)
    while queue:
        key = queue.pop()
        if key in out:
            continue
        out.add(key)
        t, i = key
        if t != "fact":
            continue
        row = c.execute("SELECT superseded_by FROM facts WHERE id=?", (i,)).fetchone()
        if row and row[0]:
            queue.append(("fact", row[0]))
        queue += [
            ("fact", r[0]) for r in c.execute("SELECT id FROM facts WHERE superseded_by=?", (i,))
        ]
    return out


def _sources(c: sqlite3.Connection, items: set[tuple[str, str]]) -> set[str]:
    out: set[str] = set()
    for t, i in items:
        if t == "entity":  # ものには出典の発言が無い(出来事・事実の側にある)
            continue
        row = c.execute(f"SELECT source_message_ids FROM {TABLES[t]} WHERE id=?", (i,)).fetchone()
        if row:
            out |= set(json_str_list(row[0]))
    return out


def _brief(c: sqlite3.Connection, item_type: str, item_id: str) -> dict[str, Any]:
    row = snapshot(c, item_type, item_id) or {}
    return {
        "item_type": item_type,
        "item_id": item_id,
        "text": item_text(item_type, row),
        "status": row.get("status"),
    }
