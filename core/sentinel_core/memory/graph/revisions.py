"""行の読み書きと変更の記録(低い層)。

事実・出来事・ものを書き換えるときは、必ず tracked() を通す。中身とノードを
同じトランザクションでそろえ、変更前後の行を mem_revisions に残す。
取り消し(_revert)は、記録を消さずに「逆の変更」を新しく記録する。
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sentinel_core.memory.graph.base import (
    _ENTITY_IN,
    _KEY_FIELDS,
    _SKIP_FIELDS,
    TABLES,
    TEXT_COLUMN,
    Batch,
    ConflictError,
    _short,
    aliases_of,
    item_text,
    new_id,
)
from sentinel_core.memory.graph.dates import node_status
from sentinel_core.memory.store import now_iso


def default_origin(item_type: str, row: dict[str, Any]) -> str:
    """新しいノードの確かさの区別。推測の事実は inferred、ほかは LLM が取り出したもの。"""
    if item_type == "fact" and row.get("kind") == "inference":
        return "inferred"
    return "extracted"


def snapshot(c: sqlite3.Connection, item_type: str, item_id: str) -> dict[str, Any] | None:
    """今の行をまるごと dict で(無ければ None)。事実・出来事にはノードの origin も足す。

    entity は別名(aliases)も一緒に入れる(別名の追加も、取り消せる変更にするため)。
    """
    if item_type == "entity":
        row = c.execute(
            f"SELECT * FROM mem_nodes WHERE id=? AND kind IN ({_ENTITY_IN})", (item_id,)
        ).fetchone()
        if row is None:
            return None
        snap = dict(row)
        snap["aliases"] = aliases_of(c, item_id)
        return snap
    row = c.execute(f"SELECT * FROM {TABLES[item_type]} WHERE id=?", (item_id,)).fetchone()
    if row is None:
        return None
    snap = dict(row)
    if item_type in TEXT_COLUMN:
        node = c.execute("SELECT origin FROM mem_nodes WHERE id=?", (item_id,)).fetchone()
        snap["origin"] = node["origin"] if node else default_origin(item_type, snap)
    return snap


def sync_node(
    c: sqlite3.Connection, item_type: str, item_id: str, origin: str | None = None
) -> None:
    """事実・出来事の行に合わせて、ノードの行を作る/直す/消す。

    origin を渡せばそれにする(マスターが確かめた = confirmed など)。渡さなければ今の値のまま
    (ノードがまだ無ければ default_origin)。
    """
    row = c.execute(f"SELECT * FROM {TABLES[item_type]} WHERE id=?", (item_id,)).fetchone()
    if row is None:
        c.execute("DELETE FROM mem_nodes WHERE id=?", (item_id,))
        return
    r = dict(row)
    if origin is None:
        node = c.execute("SELECT origin FROM mem_nodes WHERE id=?", (item_id,)).fetchone()
        origin = node["origin"] if node else default_origin(item_type, r)
    status = node_status(r)
    if item_type == "fact":
        values = (
            item_id,
            "fact",
            r["content"],
            origin,
            r["confidence"],
            r["importance"],
            status,
            r["source_character_id"],
            r.get("valid_from"),  # いつから正しいか(段階6。分からなければ空)
            # いつまで正しかったか(状況が変わった古い版)。無ければ予定・約束の期限
            r.get("valid_to") or r["expires_at"],
            r["created_at"],
            r["updated_at"],
        )
    else:
        values = (
            item_id,
            "episode",
            r["summary"],
            origin,
            1.0,  # 出来事は「あったこと」そのもの。確かさは事実ほど揺れない
            r["importance"],
            status,
            r["character_id"],
            r["started_at"],  # 出来事の有効期間 = 会話の始まりから終わり
            r["ended_at"],
            r["created_at"],
            now_iso(),
        )
    c.execute(
        "INSERT INTO mem_nodes(id,kind,label,origin,confidence,importance,status,character_id,"
        "valid_from,valid_to,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET label=excluded.label, origin=excluded.origin, "
        "confidence=excluded.confidence, importance=excluded.importance, "
        "status=excluded.status, character_id=excluded.character_id, "
        "valid_from=excluded.valid_from, valid_to=excluded.valid_to, "
        "updated_at=excluded.updated_at",
        values,
    )


def index_text(c: sqlite3.Connection, item_type: str, item_id: str, text: str | None) -> None:
    """キーワード検索の索引を、今の文に合わせる(文が変われば埋め込みも作り直しにする)。"""
    c.execute("DELETE FROM memory_fts WHERE item_id=?", (item_id,))
    c.execute("DELETE FROM memory_embeddings WHERE item_id=?", (item_id,))
    if text:
        c.execute(
            "INSERT INTO memory_fts(text,item_type,item_id) VALUES(?,?,?)",
            (text, item_type, item_id),
        )


def record(
    c: sqlite3.Connection,
    batch: Batch,
    action: str,
    item_type: str,
    item_id: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    c.execute(
        "INSERT INTO mem_revisions(id,batch_id,actor,action,item_type,item_id,before_json,"
        "after_json,reason,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            new_id(),
            batch.id,
            batch.actor,
            action,
            item_type,
            item_id,
            None if before is None else json.dumps(before, ensure_ascii=False),
            None if after is None else json.dumps(after, ensure_ascii=False),
            batch.reason,
            now_iso(),
        ),
    )


@contextmanager
def tracked(
    c: sqlite3.Connection,
    batch: Batch,
    action: str,
    item_type: str,
    item_id: str,
    *,
    origin: str | None = None,
) -> Iterator[None]:
    """この中で行を書き換えると、ノードをそろえ、変更前後を記録する。

    使い方: `with tracked(c, batch, "edit", "fact", fid): c.execute("UPDATE facts ...")`
    """
    before = snapshot(c, item_type, item_id)
    yield
    if item_type in TEXT_COLUMN:
        sync_node(c, item_type, item_id, origin)
    after = snapshot(c, item_type, item_id)
    if _differs(before, after):
        record(c, batch, action, item_type, item_id, before, after)


def _differs(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    if a is None or b is None:
        return a is not b
    keys = (set(a) | set(b)) - _SKIP_FIELDS
    return any(a.get(k) != b.get(k) for k in keys)


def _write_row(
    c: sqlite3.Connection, item_type: str, item_id: str, state: dict[str, Any] | None
) -> None:
    """行を state の通りにする(None なら消す)。索引とノードもそろえる。"""
    table = TABLES[item_type]
    if item_type == "entity":
        # 別名は行の外(mem_aliases)にあるので、行と一緒に state の通りにそろえる
        c.execute("DELETE FROM mem_aliases WHERE node_id=?", (item_id,))
        for a in [] if state is None else state.get("aliases") or []:
            c.execute(
                "INSERT OR IGNORE INTO mem_aliases(node_id,alias,created_at) VALUES(?,?,?)",
                (item_id, a, now_iso()),
            )
    if state is None:
        c.execute(f"DELETE FROM {table} WHERE id=?", (item_id,))
    else:
        cols = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
        values = {k: state.get(k) for k in cols if k != "id"}
        if "updated_at" in values:
            values["updated_at"] = now_iso()  # 取り消しも1つの変更
        exists = c.execute(f"SELECT 1 FROM {table} WHERE id=?", (item_id,)).fetchone()
        if exists:
            sets = ", ".join(f"{k}=:{k}" for k in values)
            c.execute(f"UPDATE {table} SET {sets} WHERE id=:id", {**values, "id": item_id})
        else:
            names = ", ".join(["id", *values])
            marks = ", ".join(f":{k}" for k in ["id", *values])
            c.execute(f"INSERT INTO {table}({names}) VALUES({marks})", {**values, "id": item_id})
    if item_type in TEXT_COLUMN:
        text = None if state is None else state.get(TEXT_COLUMN[item_type])
        current = c.execute(
            "SELECT text FROM memory_fts WHERE item_id=? LIMIT 1", (item_id,)
        ).fetchone()
        if (current["text"] if current else None) != text:
            index_text(c, item_type, item_id, text)
        sync_node(c, item_type, item_id, None if state is None else state.get("origin"))


def _revert(c: sqlite3.Connection, batch: Batch, rev: sqlite3.Row) -> None:
    """変更の記録1件を取り消す(逆の変更を batch として記録する)。

    後から別の変更が入った列は、その変更を消さないように残す。
    取り消そうとした列そのものが後から変わっていたら ConflictError。
    """
    item_type, item_id = rev["item_type"], rev["item_id"]
    before = None if rev["before_json"] is None else json.loads(rev["before_json"])
    after = None if rev["after_json"] is None else json.loads(rev["after_json"])
    current = snapshot(c, item_type, item_id)
    if before is None and current is None:
        return  # 作ったものを取り消す。ただし、すでに無い
    target = _revert_target(item_type, before, after, current)
    if target is None and item_type != "edge":
        _unlink_all(c, batch, item_id)
    with tracked(c, batch, "undo", item_type, item_id):
        _write_row(c, item_type, item_id, target)


def _revert_target(
    item_type: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    current: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """取り消したあとの行(None なら消す)。取り消す列が後から変わっていたら ConflictError。

    - 作ったもの(before が無い)を取り消す → 消す。
      見分けに使う列(_KEY_FIELDS)が後から変わっていたら止める
    - 消したもの(after が無い)を取り消す → 戻す(段階1では起きない。将来の削除のため)
    - 直したものを取り消す → 変わった列だけ before に戻す。ほかの列は今のまま
    """
    if before is None:
        if current is not None and any(
            current.get(k) != after.get(k) for k in _KEY_FIELDS if after and k in after
        ):
            raise ConflictError(_conflict_text(item_type, current))
        return None
    if after is None:
        if current is not None:
            raise ConflictError(_conflict_text(item_type, current))
        return before
    if current is None:
        raise ConflictError("取り消す記憶が、もうありません(完全に削除された可能性があります)")
    changed = [k for k in after if k not in _SKIP_FIELDS and before.get(k) != after.get(k)]
    if any(current.get(k) != after.get(k) for k in changed):
        raise ConflictError(_conflict_text(item_type, current))
    target = dict(current)
    for k in changed:
        target[k] = before.get(k)
    return target


def _unlink_all(c: sqlite3.Connection, batch: Batch, item_id: str) -> None:
    """点を消すときは、ほかの操作で張られた線も外す(端の無い線を残さない)。

    外した線もこの取り消しの中で記録するので、取り消しを取り消せば線も戻る。
    """
    for e in c.execute(
        "SELECT id FROM mem_edges WHERE src=? OR dst=?", (item_id, item_id)
    ).fetchall():
        with tracked(c, batch, "unlink", "edge", e["id"]):
            c.execute("DELETE FROM mem_edges WHERE id=?", (e["id"],))


def _conflict_text(item_type: str, row: dict[str, Any]) -> str:
    text = item_text(item_type, row) or item_type
    return (
        f"「{_short(str(text))}」は、この変更のあとにも変更されています。"
        "新しい方の変更から順に取り消してください"
    )
