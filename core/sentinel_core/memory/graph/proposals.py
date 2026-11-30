"""提案(段階5): 整理係が出した重複・食い違いを、マスターが決める。"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sentinel_core.memory.graph.base import (
    Batch,
    GraphError,
    NotFoundError,
    _item_type_of,
    connect,
    item_text,
)
from sentinel_core.memory.graph.dates import _newer_first, local_day
from sentinel_core.memory.graph.edits import _judge_edge
from sentinel_core.memory.graph.history import HistoryMixin
from sentinel_core.memory.graph.links import add_edge, has_edge
from sentinel_core.memory.graph.revisions import snapshot, tracked
from sentinel_core.memory.store import now_iso


class ProposalsMixin(HistoryMixin):
    """MemoryGraph の一部。提案(段階5): 整理係が出した重複・食い違いを、マスターが決める。"""

    _path: Path

    # --- 提案(段階5): 整理係が出した重複・食い違いを、マスターが決める ---
    def proposals(self, which: str = "open", limit: int = 200) -> list[dict[str, Any]]:
        """提案の一覧(新しい順)。which: open(未決・保留)/ decided(承認・却下)/ all。

        組の両方の記憶の今の中身を付ける(提案のあとで直した・忘れた記憶は status で分かる)。
        """
        statuses = {
            "open": ("pending", "held"),
            "decided": ("approved", "rejected"),
            "all": ("pending", "held", "approved", "rejected"),
        }.get(which)
        if statuses is None:
            raise GraphError("which は open / decided / all のどれかです")
        marks = ",".join("?" * len(statuses))
        with connect(self._path) as c:
            rows = [
                dict(r)
                for r in c.execute(
                    f"SELECT * FROM mem_proposals WHERE status IN ({marks}) "
                    "ORDER BY COALESCE(decided_at, created_at) DESC, rowid DESC LIMIT ?",
                    (*statuses, limit),
                )
            ]
            for r in rows:
                if r["item_type"] == "edge":
                    # 弱い推測の見直し: a_id が線の ID。組の両方には、線の両端の記憶を入れる
                    edge = _proposal_edge(c, r["a_id"])
                    r["edge"] = edge
                    for side, end in (("a", "src"), ("b", "dst")):
                        r[side] = (
                            _proposal_item(c, _item_type_of(edge[f"{end}_kind"]), edge[end])
                            if edge
                            else {"id": "", "text": None, "status": "deleted"}
                        )
                    continue
                r["a"] = _proposal_item(c, r["item_type"], r["a_id"])
                r["b"] = _proposal_item(c, r["item_type"], r["b_id"])
        return rows

    def decide_proposal(self, proposal_id: str, action: str) -> dict[str, Any]:
        """提案を決める。action:
        - keep_a / keep_b: その方を残し、もう片方を「古い版」にする(重複はまとめる、
          食い違いは片方を正しいとする)。ものは、別名とつながりを残す方へ移す
        - changed: 食い違い(事実)の「どちらも、その時は正しかった」(段階6)。新しい方を残し、
          古い方は「その日まで正しかった」(valid_to)版にする。どちらが新しいかは「いつから」、
          無ければ覚えた日で決める
        - confirm / remove: 弱い推測の関係の見直し(item_type = edge)。合っている → 確認済み、
          違う → 却下(思い出しで通らなくなる)
        - reject: 違う(別のこと・両方正しい。関係の見直しなら「そのまま残す」)。もう提案しない
        - hold: 保留(あとで決める)
        承認(keep_*)の変更は変更の記録に残り、取り消すと提案は未決に戻る。
        """
        if action not in _DECIDE:
            raise GraphError(
                "action は keep_a / keep_b / changed / confirm / remove / reject / hold の"
                "どれかです"
            )
        with connect(self._path) as c:
            p = c.execute("SELECT * FROM mem_proposals WHERE id=?", (proposal_id,)).fetchone()
            _check_decision(p, action)
            return _DECIDE[action](c, p, action, now_iso())

    def reopen_proposal(self, proposal_id: str) -> dict[str, Any]:
        """決めた・保留した提案を未決に戻す。承認したものは、その変更を取り消してから戻す。"""
        with connect(self._path) as c:
            p = c.execute("SELECT * FROM mem_proposals WHERE id=?", (proposal_id,)).fetchone()
        if p is None or p["status"] == "clear":
            raise NotFoundError("その提案は見つかりません")
        if p["status"] == "approved" and p["batch_id"]:
            done = self.undo(p["batch_id"])  # 取り消すと undo の中で未決に戻る
            return {"proposal_id": proposal_id, "status": "pending", "batch_id": done["batch_id"]}
        with connect(self._path) as c:
            c.execute(
                "UPDATE mem_proposals SET status='pending', decided_at=NULL WHERE id=?",
                (proposal_id,),
            )
        return {"proposal_id": proposal_id, "status": "pending", "batch_id": None}


def _proposal_item(c: sqlite3.Connection, item_type: str, item_id: str) -> dict[str, Any]:
    """提案の画面に出す、組の片方の記憶の要点。完全に削除したものは status = deleted。"""
    row = snapshot(c, item_type, item_id)
    if row is None:
        return {"id": item_id, "text": None, "status": "deleted"}
    out = {
        "id": item_id,
        "text": item_text(item_type, row),
        "status": row["status"],
        "created_at": row.get("created_at"),
        "importance": row.get("importance"),
    }
    if item_type == "fact":
        out["category"] = row.get("category")
    else:
        out["kind"] = row.get("kind")
        out["aliases"] = row.get("aliases") or []
    return out


def _supersede_fact(c: sqlite3.Connection, batch: Batch, keep: str, drop: str, why: str) -> None:
    """事実 drop を keep の古い版にする(行は消さない。取り消せる)。"""
    now = now_iso()
    with tracked(c, batch, "merge", "fact", drop):
        c.execute(
            "UPDATE facts SET status='superseded', superseded_by=?, updated_at=? WHERE id=?",
            (keep, now, drop),
        )
    with tracked(c, batch, "confirm", "fact", keep, origin="confirmed"):
        # マスターが「こちらが正しい」と選んだので、確かめた記憶にする
        c.execute("UPDATE facts SET confidence=1.0, updated_at=? WHERE id=?", (now, keep))
    add_edge(c, batch, keep, drop, "supersedes", origin="confirmed", rationale=why)


def _change_fact(
    c: sqlite3.Connection, batch: Batch, new: dict[str, Any], old: dict[str, Any], why: str
) -> None:
    """古い事実を「状況が変わる前の版」にする(段階6)。

    新しい方に「いつから」が無ければ覚えた日にし、古い方は「その日まで正しかった」にする。
    """
    now = now_iso()
    since = new.get("valid_from") or local_day(new.get("created_at"))
    with tracked(c, batch, "change", "fact", old["id"]):
        c.execute(
            "UPDATE facts SET status='superseded', superseded_by=?, valid_to=?, updated_at=? "
            "WHERE id=?",
            (new["id"], since, now, old["id"]),
        )
    with tracked(c, batch, "confirm", "fact", new["id"], origin="confirmed"):
        c.execute(
            "UPDATE facts SET confidence=1.0, valid_from=?, updated_at=? WHERE id=?",
            (since, now, new["id"]),
        )
    add_edge(c, batch, new["id"], old["id"], "supersedes", origin="confirmed", rationale=why)


def _merge_entity(c: sqlite3.Connection, batch: Batch, keep: str, drop: str, why: str) -> None:
    """もの drop を keep へまとめる。名前と別名は keep の別名へ、つながりは keep へ移す。

    keep に同じ種類の線がすでにある相手への線は移さない(drop に残る。二重にしない)。
    drop は「古い版」にして、keep → drop の置き換えの線で結ぶ(取り消せる)。
    """
    k = snapshot(c, "entity", keep) or {}
    d = snapshot(c, "entity", drop) or {}
    now = now_iso()
    with tracked(c, batch, "merge", "entity", keep):
        names = [d.get("label"), *(d.get("aliases") or [])]
        for a in dict.fromkeys(str(x).strip() for x in names if x):
            if a and a != k.get("label"):
                c.execute(
                    "INSERT OR IGNORE INTO mem_aliases(node_id,alias,created_at) VALUES(?,?,?)",
                    (keep, a, now),
                )
        c.execute(
            "UPDATE mem_nodes SET importance=MAX(importance, ?), origin='confirmed', "
            "confidence=1.0, updated_at=? WHERE id=?",
            (float(d.get("importance") or 0), now, keep),
        )
    for e in c.execute(
        "SELECT id, src, dst, type FROM mem_edges WHERE (src=? OR dst=?) "
        "AND NOT ((src=? AND dst=?) OR (src=? AND dst=?))",
        (drop, drop, keep, drop, drop, keep),
    ).fetchall():
        other = e["dst"] if e["src"] == drop else e["src"]
        if has_edge(c, keep, other, e["type"]):
            continue
        with tracked(c, batch, "edit", "edge", e["id"]):
            col = "src" if e["src"] == drop else "dst"
            c.execute(
                f"UPDATE mem_edges SET {col}=?, updated_at=? WHERE id=?", (keep, now, e["id"])
            )
    with tracked(c, batch, "merge", "entity", drop):
        c.execute("UPDATE mem_nodes SET status='superseded', updated_at=? WHERE id=?", (now, drop))
    # 名前が変わったので、埋め込みを作り直す(関係の推測の候補探しで使う)
    c.execute("DELETE FROM memory_embeddings WHERE item_id=?", (keep,))
    add_edge(c, batch, keep, drop, "supersedes", origin="confirmed", rationale=why)


def _proposal_edge(c: sqlite3.Connection, edge_id: str) -> dict[str, Any] | None:
    """見直しの提案の線の要点(両端の記憶の文も)。完全に削除した線は None。"""
    row = c.execute(
        "SELECT e.id, e.type, e.origin, e.confidence, e.status, e.rationale, e.created_at, "
        "e.src, e.dst, s.kind AS src_kind, d.kind AS dst_kind FROM mem_edges e "
        "LEFT JOIN mem_nodes s ON s.id=e.src LEFT JOIN mem_nodes d ON d.id=e.dst WHERE e.id=?",
        (edge_id,),
    ).fetchone()
    return None if row is None else dict(row)


def _check_decision(p: sqlite3.Row | None, action: str) -> None:
    """その提案に、その決め方を選べるか。選べなければ GraphError(無ければ NotFoundError)。"""
    if p is None or p["status"] == "clear":
        raise NotFoundError("その提案は見つかりません")
    if p["status"] in ("approved", "rejected"):
        raise GraphError("この提案は、もう決めてあります。先に「戻す」で未決に戻してください")
    edge = p["item_type"] == "edge"
    pair_action = action in ("keep_a", "keep_b", "changed")
    edge_action = action in ("confirm", "remove")
    if (edge and pair_action) or (not edge and edge_action):
        raise GraphError("関係の見直しは confirm / remove、組の提案は keep_a / keep_b で決めます")
    if action == "changed" and (p["kind"] != "conflict" or p["item_type"] != "fact"):
        raise GraphError("「変わった」は、事実の食い違いの提案だけで選べます")


def _decide_edge(c: sqlite3.Connection, p: sqlite3.Row, action: str, now: str) -> dict[str, Any]:
    """弱い推測の見直し(段階5): 合っている → 確認済み / 違う → 却下(線を外す)。"""
    why = (
        "見直しの提案: 推測の関係を確かめた"
        if action == "confirm"
        else "見直しの提案: 推測の関係を外した"
    )
    batch = Batch("master", why)
    _judge_edge(c, batch, p["a_id"], action == "confirm")
    _approve(c, p["id"], now, batch.id)
    return {
        "proposal_id": p["id"],
        "status": "approved",
        "batch_id": batch.id,
        "item_id": p["a_id"],
    }


def _decide_close(c: sqlite3.Connection, p: sqlite3.Row, action: str, now: str) -> dict[str, Any]:
    """違う(reject。もう提案しない)・保留(hold。あとで決める)。記憶は変えない。"""
    status = "rejected" if action == "reject" else "held"
    c.execute(
        "UPDATE mem_proposals SET status=?, decided_at=? WHERE id=?",
        (status, now if status == "rejected" else None, p["id"]),
    )
    return {"proposal_id": p["id"], "status": status, "batch_id": None}


def _decide_pair(c: sqlite3.Connection, p: sqlite3.Row, action: str, now: str) -> dict[str, Any]:
    """組の提案を承認する: 片方を残す(keep_a / keep_b)か、状況が変わった(changed)。"""
    keep, drop = (p["a_id"], p["b_id"]) if action == "keep_a" else (p["b_id"], p["a_id"])
    rows = {}
    for i in (keep, drop):
        row = snapshot(c, p["item_type"], i)
        if row is None or row["status"] != "active":
            raise GraphError(
                "どちらかの記憶が、提案のあとで変わっています(直した・忘れた)。"
                "この提案は「違う」で閉じてください"
            )
        rows[i] = row
    if action == "changed":
        keep, drop = _newer_first(rows[p["a_id"]], rows[p["b_id"]])
        why = "提案を承認: 状況が変わった(前の方も、その時は正しかった)"
    elif p["kind"] == "merge":
        why = "提案を承認: 同じこととしてまとめた"
    else:
        why = "提案を承認: 食い違いの片方を正しいとした"
    batch = Batch("master", why)
    if action == "changed":
        _change_fact(c, batch, rows[keep], rows[drop], why)
    elif p["item_type"] == "entity":
        _merge_entity(c, batch, keep, drop, why)
    else:
        _supersede_fact(c, batch, keep, drop, why)
    _approve(c, p["id"], now, batch.id)
    return {
        "proposal_id": p["id"],
        "status": "approved",
        "batch_id": batch.id,
        "item_id": keep,
    }


def _approve(c: sqlite3.Connection, proposal_id: str, now: str, batch_id: str) -> None:
    """提案を承認済みにする。取り消すと未決に戻せるように、変更の操作(batch)を覚える。"""
    c.execute(
        "UPDATE mem_proposals SET status='approved', decided_at=?, batch_id=? WHERE id=?",
        (now, batch_id, proposal_id),
    )


# 決め方 → 処理。この表に無い決め方はエラー
_DECIDE: dict[str, Callable[[sqlite3.Connection, sqlite3.Row, str, str], dict[str, Any]]] = {
    "keep_a": _decide_pair,
    "keep_b": _decide_pair,
    "changed": _decide_pair,
    "confirm": _decide_edge,
    "remove": _decide_edge,
    "reject": _decide_close,
    "hold": _decide_close,
}
