"""記憶の窓の「直す」操作: 文の書き換え、忘れる・戻す、しまい込み、確かめる、推測の線の判定。"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from sentinel_core.memory.graph.base import (
    EDITABLE,
    ENTITY_KINDS,
    TABLES,
    TEXT_COLUMN,
    Batch,
    GraphError,
    NotFoundError,
    _check_type,
    connect,
    new_id,
)
from sentinel_core.memory.graph.dates import local_day
from sentinel_core.memory.graph.links import add_edge
from sentinel_core.memory.graph.revisions import index_text, snapshot, tracked
from sentinel_core.memory.store import now_iso


class EditsMixin:
    """MemoryGraph の一部。記憶の窓の「直す」操作。"""

    _path: Path

    # --- 直す ---
    def edit(
        self, item_type: str, item_id: str, changes: dict[str, Any], changed: bool = False
    ) -> dict[str, Any]:
        """マスターが画面で直す。changes は直す列だけ(content/summary, category, importance,
        expires_at, pinned, valid_from)。

        事実の文を直したときは上書きしない: 直した文で新しい版を作り、古い版は「置き換え済み」にして
        supersedes の線でつなぐ(ADR 0116 論点6)。直した版は「マスターが確かめた」(confirmed)。
        文以外(分類・重要度・期限・固定・いつから)だけなら、その行を直す(変更前は履歴に残る)。

        changed(段階6): 文を直したのが「状況が変わった」ためか。True なら、古い版は
        「その日まで正しかった」(valid_to)、新しい版は「その日から」(valid_from。指定が無ければ
        今日)にする。False(間違いを直した)なら、新しい版は古い版の「いつから」を引き継ぐ。
        """
        _check_type(item_type)
        unknown = set(changes) - EDITABLE[item_type]
        if unknown:
            raise GraphError(f"直せない項目です: {', '.join(sorted(unknown))}")
        batch = Batch("master", "画面で直した")
        if item_type == "entity":
            return self._edit_entity(batch, item_id, changes)
        with connect(self._path) as c:
            row = _active_row(c, item_type, item_id)
            new_text = changes.get(TEXT_COLUMN[item_type])
            target, origin = self._edit_text(
                c, batch, item_type, item_id, row, new_text, changes, changed
            )
            sets = _edit_sets(item_type, changes, new_text, new_version=target != item_id)
            if sets or origin:
                _apply_edit(c, batch, item_type, target, sets, origin)
        return {"batch_id": batch.id, "item_id": target}

    def _edit_text(
        self,
        c: sqlite3.Connection,
        batch: Batch,
        item_type: str,
        item_id: str,
        row: dict[str, Any],
        new_text: str | None,
        changes: dict[str, Any],
        changed: bool,
    ) -> tuple[str, str | None]:
        """文を直したときの扱い。(書き込む先の ID, ノードの origin)を返す。

        事実の文が変わったら新しい版を作り、その ID を返す。出来事の文が変わったら
        「確かめた」(confirmed)にする。文が変わらなければ、そのまま。
        """
        if item_type == "fact" and new_text is not None and new_text != row["content"]:
            if changed:
                since = changes.get("valid_from") or local_day(now_iso())
            else:
                since = changes.get("valid_from", row["valid_from"])
            return self._new_version(c, batch, row, new_text, since, changed), None
        if new_text is not None and new_text != row[TEXT_COLUMN[item_type]]:
            return item_id, "confirmed"  # 出来事の文を直した = 確かめた
        return item_id, None

    def _edit_entity(self, batch: Batch, item_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        """ものを直す(名前・種類・別名・重要度)。行をそのまま直す(変更前は履歴に残る)。

        名前・種類・別名を直したら「マスターが確かめた」(confirmed)にする。
        """
        if "kind" in changes and changes["kind"] not in ENTITY_KINDS:
            raise GraphError(f"種類は {', '.join(ENTITY_KINDS)} のどれかです")
        with connect(self._path) as c:
            row = snapshot(c, "entity", item_id)
            if row is None:
                raise NotFoundError("その記憶は見つかりません")
            if row["status"] != "active":
                raise GraphError("忘れたものは直せません。先に「思い出す」で戻してください")
            sets = {k: v for k, v in changes.items() if k != "aliases"}
            if {"label", "kind", "aliases"} & set(changes):
                sets["origin"] = "confirmed"
                sets["confidence"] = 1.0
            sets["updated_at"] = now_iso()
            if {"label", "kind", "aliases"} & set(changes):
                # 埋め込みの文(種類・名前・別名)が変わったので作り直す(関係の推測で使う)
                c.execute("DELETE FROM memory_embeddings WHERE item_id=?", (item_id,))
            with tracked(c, batch, "edit", "entity", item_id):
                cols = ", ".join(f"{k}=:{k}" for k in sets)
                c.execute(f"UPDATE mem_nodes SET {cols} WHERE id=:id", {**sets, "id": item_id})
                if "aliases" in changes:
                    label = str(sets.get("label", row["label"]))
                    c.execute("DELETE FROM mem_aliases WHERE node_id=?", (item_id,))
                    for a in dict.fromkeys(str(x).strip() for x in changes["aliases"]):
                        if a and a != label:
                            c.execute(
                                "INSERT INTO mem_aliases(node_id,alias,created_at) VALUES(?,?,?)",
                                (item_id, a, now_iso()),
                            )
        return {"batch_id": batch.id, "item_id": item_id}

    @staticmethod
    def _new_version(
        c: sqlite3.Connection,
        batch: Batch,
        old: dict[str, Any],
        text: str,
        valid_from: str | None = None,
        changed: bool = False,
    ) -> str:
        """直した文で新しい版を作り、古い版を置き換え済みにする。

        changed なら古い版に valid_to(= 新しい版の valid_from)を入れる(状況が変わった)。
        """
        nid = new_id()
        now = now_iso()
        with tracked(c, batch, "change" if changed else "revise", "fact", nid, origin="confirmed"):
            c.execute(
                "INSERT INTO facts(id,category,content,kind,confidence,importance,pinned,"
                "expires_at,source_message_ids,source_character_id,extractor_model,"
                "created_at,updated_at,valid_from) VALUES(?,?,?,'fact',1.0,?,?,?,?,?,NULL,?,?,?)",
                (
                    nid,
                    old["category"],
                    text,
                    old["importance"],
                    old["pinned"],
                    old["expires_at"],
                    old["source_message_ids"],
                    old["source_character_id"],
                    now,
                    now,
                    valid_from,
                ),
            )
            index_text(c, "fact", nid, text)
        with tracked(c, batch, "supersede", "fact", old["id"]):
            c.execute(
                "UPDATE facts SET status='superseded', superseded_by=?, updated_at=?, valid_to=? "
                "WHERE id=?",
                (nid, now, valid_from if changed else None, old["id"]),
            )
        add_edge(
            c,
            batch,
            nid,
            old["id"],
            "supersedes",
            origin="confirmed",
            rationale="マスターが画面で直した(状況が変わった)"
            if changed
            else "マスターが画面で直した",
        )
        return nid

    def set_status(self, item_type: str, item_id: str, status: str) -> dict[str, Any]:
        """忘れる(forgotten)/ しまう(archived)/ 思い出す(active に戻す)。

        忘れても、しまっても、行も原文も残る。しまうのは事実と出来事だけ(段階5)。
        active に戻すと、しまった印も外す。
        """
        _check_type(item_type)
        if status not in ("active", "forgotten", "archived"):
            raise GraphError("状態は active / forgotten / archived のどれかです")
        if status == "archived" and item_type not in TEXT_COLUMN:
            raise GraphError("しまえるのは事実と出来事だけです")
        action = {"forgotten": "forget", "archived": "archive", "active": "restore"}[status]
        reason = {
            "forgotten": "画面で忘れさせた",
            "archived": "画面でしまった",
            "active": "画面で思い出させた",
        }[status]
        batch = Batch("master", reason)
        with connect(self._path) as c:
            row = snapshot(c, item_type, item_id)
            if row is None:
                raise NotFoundError("その記憶は見つかりません")
            if row["status"] == "superseded" and status == "active":
                raise GraphError("置き換え済みの古い版は戻せません。新しい版を直してください")
            if status == "archived" and row["status"] != "active":
                raise GraphError("しまえるのは、使っている記憶だけです")
            with tracked(c, batch, action, item_type, item_id):
                if status == "archived":
                    c.execute(
                        f"UPDATE {TABLES[item_type]} SET archived_at=? WHERE id=?",
                        (now_iso(), item_id),
                    )
                else:
                    stamped = item_type in ("fact", "entity")  # 出来事の表には更新日時が無い
                    sets = "status=?" + (", updated_at=?" if stamped else "")
                    if item_type in TEXT_COLUMN and status == "active":
                        sets += ", archived_at=NULL"
                    args: list[Any] = [status] + ([now_iso()] if stamped else [])
                    c.execute(f"UPDATE {TABLES[item_type]} SET {sets} WHERE id=?", (*args, item_id))
        return {"batch_id": batch.id, "item_id": item_id}

    def archive(self, items: Sequence[tuple[str, str]], reason: str) -> str | None:
        """整理係が記憶をしまう(段階5)。1回の整理で1つの操作にまとめる(まとめて取り消せる)。

        しまうのは「軽い変更」なので提案にせず自動で行う(設計書 §6。マスターの決定 2026-11-29)。
        しまった記憶を返答に使ったら、次の整理で戻す(restore_used)。戻り値は操作の ID。
        """
        return self._set_archived(items, reason, archived=True)

    def restore_used(self, reason: str) -> tuple[str | None, int]:
        """しまったあとで、返答に使った(参照履歴にある)記憶を戻す。(操作の ID, 件数)。"""
        with connect(self._path) as c:
            rows = c.execute(
                "SELECT DISTINCT r.item_type, r.item_id FROM recall_traces r "
                "JOIN turn_logs t ON t.id=r.turn_id "
                "LEFT JOIN facts f ON r.item_type='fact' AND f.id=r.item_id "
                "LEFT JOIN episodes e ON r.item_type='episode' AND e.id=r.item_id "
                "WHERE COALESCE(f.archived_at, e.archived_at) IS NOT NULL "
                "AND t.started_at >= COALESCE(f.archived_at, e.archived_at)"
            ).fetchall()
        items = [(r[0], r[1]) for r in rows]
        return self._set_archived(items, reason, archived=False), len(items)

    def _set_archived(
        self, items: Sequence[tuple[str, str]], reason: str, *, archived: bool
    ) -> str | None:
        if not items:
            return None
        batch = Batch("organizer", reason)
        now = now_iso()
        with connect(self._path) as c:
            for item_type, item_id in items:
                if item_type not in TEXT_COLUMN:
                    continue
                with tracked(c, batch, "archive" if archived else "unarchive", item_type, item_id):
                    c.execute(
                        f"UPDATE {TABLES[item_type]} SET archived_at=? WHERE id=?",
                        (now if archived else None, item_id),
                    )
        return batch.id

    def confirm(self, item_type: str, item_id: str) -> dict[str, Any]:
        """「合っている」と確かめる。推測(inference)は事実になり、確かさは 1.0 になる。"""
        _check_type(item_type)
        batch = Batch("master", "画面で確かめた")
        with connect(self._path) as c:
            if snapshot(c, item_type, item_id) is None:
                raise NotFoundError("その記憶は見つかりません")
            with tracked(c, batch, "confirm", item_type, item_id, origin="confirmed"):
                if item_type == "fact":
                    c.execute(
                        "UPDATE facts SET kind='fact', confidence=1.0, updated_at=? WHERE id=?",
                        (now_iso(), item_id),
                    )
                elif item_type == "entity":  # ものはノードの行そのものを直す
                    c.execute(
                        "UPDATE mem_nodes SET origin='confirmed', confidence=1.0, updated_at=? "
                        "WHERE id=?",
                        (now_iso(), item_id),
                    )
        return {"batch_id": batch.id, "item_id": item_id}

    # --- 推測の線を確かめる(段階3) ---
    def judge_edge(self, edge_id: str, correct: bool) -> dict[str, Any]:
        """AI が推測した関係(線)を、マスターが「合っている」「違う」と判断する。

        合っている → 確認済み(confirmed)にし、確かさを 1.0 に(画面で実線になる)。
        違う → 却下(rejected)にする。行は消さずに残し、同じ組を二度と推測しない。
        どちらも変更の記録に残るので、元に戻せる。
        """
        batch = Batch("master", "推測の関係を確かめた" if correct else "推測の関係を却下した")
        with connect(self._path) as c:
            _judge_edge(c, batch, edge_id, correct)
        return {"batch_id": batch.id, "item_id": edge_id}


def _judge_edge(c: sqlite3.Connection, batch: Batch, edge_id: str, correct: bool) -> None:
    """推測の線を確認済みにする / 却下する(変更の記録に残る)。"""
    row = snapshot(c, "edge", edge_id)
    if row is None:
        raise NotFoundError("その関係は見つかりません")
    if row["status"] != "active":
        raise GraphError("この関係は、もう使っていません")
    action = "confirm" if correct else "reject"
    with tracked(c, batch, action, "edge", edge_id):
        if correct:
            c.execute(
                "UPDATE mem_edges SET origin='confirmed', confidence=1.0, updated_at=? WHERE id=?",
                (now_iso(), edge_id),
            )
        else:
            c.execute(
                "UPDATE mem_edges SET status='rejected', updated_at=? WHERE id=?",
                (now_iso(), edge_id),
            )


def _active_row(c: sqlite3.Connection, item_type: str, item_id: str) -> dict[str, Any]:
    """直してよい(使っている)記憶の行。無ければ NotFoundError、忘れた・古い版なら GraphError。"""
    row = snapshot(c, item_type, item_id)
    if row is None:
        raise NotFoundError("その記憶は見つかりません")
    if row["status"] != "active":
        raise GraphError("忘れた・置き換え済みの記憶は直せません。先に「思い出す」で戻してください")
    return row


def _edit_sets(
    item_type: str, changes: dict[str, Any], new_text: str | None, new_version: bool
) -> dict[str, Any]:
    """行に書く列(文以外)。新しい版を作ったときは「いつから」を版の側で入れてあるので外す。"""
    text_col = TEXT_COLUMN[item_type]
    sets = {k: v for k, v in changes.items() if k != text_col}
    if new_version:
        sets.pop("valid_from", None)  # 新しい版を作るときに入れた
    if item_type == "episode" and new_text is not None:
        sets["summary"] = new_text
    return sets


def _apply_edit(
    c: sqlite3.Connection,
    batch: Batch,
    item_type: str,
    target: str,
    sets: dict[str, Any],
    origin: str | None,
) -> None:
    """列を書き換える(変更の記録を残す)。出来事の文を変えたら、検索の索引も直す。"""
    with tracked(c, batch, "edit", item_type, target, origin=origin):
        if sets:
            if item_type == "fact":
                sets["updated_at"] = now_iso()
            cols = ", ".join(f"{k}=:{k}" for k in sets)
            c.execute(
                f"UPDATE {TABLES[item_type]} SET {cols} WHERE id=:id",
                {**sets, "id": target},
            )
            if "summary" in sets:
                index_text(c, item_type, target, sets["summary"])
