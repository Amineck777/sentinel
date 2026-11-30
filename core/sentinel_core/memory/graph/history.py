"""変更の一覧と、元に戻す(1回の操作をまとめて取り消す)。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sentinel_core.memory.graph.base import (
    ITEM_TYPES,
    Batch,
    GraphError,
    NotFoundError,
    _short,
    connect,
    item_text,
)
from sentinel_core.memory.graph.revisions import _revert, snapshot


class HistoryMixin:
    """MemoryGraph の一部。変更の一覧と、元に戻す(1回の操作をまとめて取り消す)。"""

    _path: Path

    def changes(self, limit: int = 50, actor: str | None = None) -> list[dict[str, Any]]:
        """最近の変更を、操作(batch)ごとに新しい順で。「元に戻す」の一覧に使う。"""
        with connect(self._path) as c:
            batches = c.execute(
                "SELECT batch_id, actor, reason, MIN(created_at) AS created_at, "
                "MAX(undone_by) AS undone_by, MIN(rowid) AS r FROM mem_revisions "
                "WHERE (:actor IS NULL OR actor=:actor) "
                "GROUP BY batch_id ORDER BY r DESC LIMIT :limit",
                {"actor": actor, "limit": limit},
            ).fetchall()
            out = []
            for b in batches:
                items = []
                for r in c.execute(
                    "SELECT action, item_type, item_id, before_json, after_json "
                    "FROM mem_revisions WHERE batch_id=? ORDER BY rowid",
                    (b["batch_id"],),
                ):
                    items.append(
                        {
                            "action": r["action"],
                            "item_type": r["item_type"],
                            "item_id": r["item_id"],
                            "before": _describe(r["item_type"], r["before_json"]),
                            "after": _describe(r["item_type"], r["after_json"]),
                        }
                    )
                out.append(
                    {
                        "batch_id": b["batch_id"],
                        "actor": b["actor"],
                        "reason": b["reason"],
                        "created_at": b["created_at"],
                        "undone_by": b["undone_by"],
                        "changes": items,
                    }
                )
        return out

    # --- 元に戻す ---
    def undo(self, batch_id: str) -> dict[str, Any]:
        """1回の操作(batch)をまとめて取り消す。取り消しも新しい操作として記録する。"""
        with connect(self._path) as c:
            revs = c.execute(
                "SELECT * FROM mem_revisions WHERE batch_id=? ORDER BY rowid DESC", (batch_id,)
            ).fetchall()
            if not revs:
                raise NotFoundError("その変更は見つかりません")
            if revs[0]["undone_by"]:
                raise GraphError("この変更は、もう取り消してあります")
            batch = Batch("master", f"取り消し({revs[0]['reason'] or revs[0]['actor']})")
            removed: list[str] = []
            kept: list[str] = []
            for rev in revs:  # 新しい変更から順に戻す(同じ操作の中の順番も逆にたどる)
                _revert(c, batch, rev)
                if rev["item_type"] in ITEM_TYPES:
                    exists = snapshot(c, rev["item_type"], rev["item_id"]) is not None
                    (kept if exists else removed).append(rev["item_id"])
            c.execute("UPDATE mem_revisions SET undone_by=? WHERE batch_id=?", (batch.id, batch_id))
            # 提案を承認した変更を取り消したら、その提案は未決に戻す(段階5。もう一度決められる)
            c.execute(
                "UPDATE mem_proposals SET status='pending', batch_id=NULL, decided_at=NULL "
                "WHERE batch_id=?",
                (batch_id,),
            )
        # 画面は、選んでいた記憶が消えたら(直した版の取り消しなど)、戻った方を選び直す
        return {
            "batch_id": batch.id,
            "reverted": len(revs),
            "removed": removed,
            "kept": [k for k in kept if k not in removed],
        }


def _describe(item_type: str, raw: str | None) -> dict[str, Any] | None:
    """変更の一覧に出す短い説明。画面が「何が変わったか」だけを見せられるよう、要点の列だけ。"""
    if raw is None:
        return None
    data = json.loads(raw)
    if item_type == "edge":
        return {"text": data.get("type"), "status": data.get("status")}
    return {
        "text": _short(item_text(item_type, data)),
        "status": data.get("status"),
        "pinned": bool(data.get("pinned")),
        "importance": data.get("importance"),
        "origin": data.get("origin"),
    }
