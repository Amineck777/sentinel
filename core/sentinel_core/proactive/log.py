"""声かけの記録と、マスターの反応(ADR 0124。DB 版23 の proactive_logs)。

1回の声かけ = 1行。reaction は次のように変わる:
  pending(言ったばかり)
    → replied(ignore_wait_min 分以内にマスターが話しかけた)
    → snoozed(「あとで」「静かにして」と言われた・吹き出しの「あとで」)
    → ignored(ignore_wait_min 分たっても返事がなかった)
gate.py はこの記録から「今日の回数」「何回続けて無視されたか」を数える。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sentinel_core.db.values import new_id
from sentinel_core.emotion.engine.base import from_iso, to_iso
from sentinel_core.proactive.triggers import Candidate

REACTIONS = ("pending", "replied", "ignored", "snoozed")


class ProactiveLog:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._db_path)) as c, c:
            c.row_factory = sqlite3.Row
            yield c

    def add(
        self,
        cid: str,
        cand: Candidate,
        line: str,
        *,
        source: str,
        now: datetime,
        session_id: str | None = None,
        message_id: str | None = None,
    ) -> str:
        """声かけを1回書く。返すのは記録の ID(画面の「あとで」ボタンが使う)。"""
        log_id = new_id()
        with self._connect() as c:
            c.execute(
                "INSERT INTO proactive_logs(id,character_id,trigger,key,line,source,session_id,"
                "message_id,created_at,reaction) VALUES(?,?,?,?,?,?,?,?,?,'pending')",
                (log_id, cid, cand.trigger, cand.key, line, source, session_id, message_id,
                 to_iso(now)),
            )  # fmt: skip
        return log_id

    def since(self, cid: str, t: datetime) -> list[dict[str, Any]]:
        """t より後の声かけ(古い順)。"""
        with self._connect() as c:
            rows = c.execute(
                "SELECT * FROM proactive_logs WHERE character_id=? AND created_at>=? "
                "ORDER BY created_at, rowid",
                (cid, to_iso(t)),
            ).fetchall()
        return [_row(r) for r in rows]

    def recent(self, cid: str, limit: int = 20) -> list[dict[str, Any]]:
        """新しい順に limit 件(画面の「声かけの様子」用)。"""
        with self._connect() as c:
            rows = c.execute(
                "SELECT * FROM proactive_logs WHERE character_id=? "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (cid, limit),
            ).fetchall()
        return [_row(r) for r in rows]

    def ignored_in_row(self, cid: str) -> int:
        """直近の声かけ(リマインダーを除く)が、何回続けて無視されたか。"""
        with self._connect() as c:
            rows = c.execute(
                "SELECT reaction FROM proactive_logs WHERE character_id=? AND trigger!='reminder' "
                "AND reaction!='pending' ORDER BY created_at DESC, rowid DESC LIMIT 10",
                (cid,),
            ).fetchall()
        n = 0
        for r in rows:
            if r["reaction"] != "ignored":
                break
            n += 1
        return n

    def react(self, cid: str, reaction: str, now: datetime, *, within_min: float) -> str | None:
        """within_min 分以内のいちばん新しい pending の声かけに、反応を付ける。付けた行の ID。"""
        if reaction not in REACTIONS:
            raise ValueError(reaction)
        with self._connect() as c:
            row = c.execute(
                "SELECT id FROM proactive_logs WHERE character_id=? AND reaction='pending' "
                "AND created_at>=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (cid, to_iso(now - timedelta(minutes=within_min))),
            ).fetchone()
            if row is None:
                return None
            c.execute(
                "UPDATE proactive_logs SET reaction=?, reacted_at=? WHERE id=?",
                (reaction, to_iso(now), row["id"]),
            )
        return str(row["id"])

    def react_id(self, log_id: str, reaction: str, now: datetime) -> bool:
        """決まった声かけ(吹き出しのボタンから)に反応を付ける。まだ pending のときだけ。"""
        with self._connect() as c:
            cur = c.execute(
                "UPDATE proactive_logs SET reaction=?, reacted_at=? "
                "WHERE id=? AND reaction='pending'",
                (reaction, to_iso(now), log_id),
            )
        return cur.rowcount > 0

    def sweep_ignored(self, now: datetime, wait_min: float) -> int:
        """wait_min 分たっても返事の無い声かけを「無視」にする。変えた数を返す。"""
        with self._connect() as c:
            cur = c.execute(
                "UPDATE proactive_logs SET reaction='ignored', reacted_at=? "
                "WHERE reaction='pending' AND created_at<?",
                (to_iso(now), to_iso(now - timedelta(minutes=wait_min))),
            )
        return cur.rowcount


def _row(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    d["created_at_dt"] = from_iso(d["created_at"])
    return d
