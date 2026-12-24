"""記憶にしていない発言と、記憶づくりの記録(進み具合・失敗・作り直し)。"""

from __future__ import annotations

import json
from typing import Any

from sentinel_core.db import new_id
from sentinel_core.memory.longterm.base import StoreBase
from sentinel_core.memory.longterm.models import PendingMessage


class JobsMixin(StoreBase):
    """LongTermStore の一部。記憶にしていない発言と、記憶づくりの記録(進み具合・失敗・作り直し)。"""

    # --- 記憶にしていない発言 ---
    def watermark(self, session_id: str) -> int:
        """そのセッションで、記憶にし終えた発言の rowid の最大値(まだ無ければ 0)。

        失敗(failed)の記録は目印にしない(次の機会にやり直すため)。
        ただし同じ範囲で3回失敗したら skipped を書いて先へ進む(scheduler.py)。
        """
        with self._tx() as c:
            row = c.execute(
                "SELECT MAX(to_rowid) FROM memory_jobs "
                "WHERE session_id=? AND status IN ('done','skipped')",
                (session_id,),
            ).fetchone()
        return int(row[0] or 0)

    def pending_messages(self, session_id: str) -> list[PendingMessage]:
        """そのセッションで、まだ記憶にしていない発言(古い順)。

        検索の結果を使って答えた返答(messages.sources あり。ADR 0119)は、中身の代わりに
        「何を調べて伝えたか」だけにする。ネットの話をマスターの事実として覚えないため。
        手元の資料(knowledge/)を使った返答も同じ。
        """
        mark = self.watermark(session_id)
        with self._tx() as c:
            rows = c.execute(
                "SELECT rowid, id, role, content, created_at, sources FROM messages "
                "WHERE session_id=? AND rowid>? AND role IN ('user','assistant') "
                "ORDER BY rowid",
                (session_id, mark),
            ).fetchall()
        return [
            PendingMessage(r[0], r[1], r[2], _searched_summary(r[5]) if r[5] else r[3], r[4])
            for r in rows
        ]

    def sessions_with_pending(self) -> list[tuple[str, str | None]]:
        """記憶にしていない発言が残っているセッション(session_id, character_id)。古い順。"""
        with self._tx() as c:
            rows = c.execute(
                "SELECT s.id, s.character_id FROM sessions s "
                "WHERE EXISTS (SELECT 1 FROM messages m WHERE m.session_id=s.id "
                "  AND m.role IN ('user','assistant') AND m.rowid > COALESCE("
                "    (SELECT MAX(j.to_rowid) FROM memory_jobs j WHERE j.session_id=s.id "
                "     AND j.status IN ('done','skipped')), 0)) "
                "ORDER BY s.updated_at, s.rowid"
            ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def failure_count(self, session_id: str, from_rowid: int) -> int:
        """同じ範囲(開始の rowid が同じ)で記憶づくりに失敗した回数。"""
        with self._tx() as c:
            row = c.execute(
                "SELECT COUNT(*) FROM memory_jobs "
                "WHERE session_id=? AND from_rowid=? AND status='failed'",
                (session_id, from_rowid),
            ).fetchone()
        return int(row[0])

    def record_job(
        self,
        *,
        session_id: str,
        character_id: str | None,
        from_rowid: int,
        to_rowid: int,
        status: str,
        model: str | None,
        started_at: str,
        duration_ms: int | None,
        error: str | None,
    ) -> None:
        """記憶を作らなかった回(skipped / failed)の記録。"""
        with self._tx() as c:
            c.execute(
                "INSERT INTO memory_jobs(id,session_id,character_id,from_rowid,to_rowid,status,"
                "model,started_at,duration_ms,error) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    new_id(),
                    session_id,
                    character_id,
                    from_rowid,
                    to_rowid,
                    status,
                    model,
                    started_at,
                    duration_ms,
                    error,
                ),
            )

    def reset_derived(self) -> dict[str, int]:
        """長期記憶(出来事・事実・索引・記憶づくりの記録)をすべて消す。原文は残す。

        記憶は原文から作る二次記録なので、記憶づくりの指示文を直したときなどに、
        これで消してから作り直せる(ADR 0105・0116)。消した件数を返す。
        注意: 画面で直した事実や固定枠の指定、記憶のグラフ(ノード・関係・変更の記録)、
        参照履歴の道すじも消える(返答の観測ログ自体は残る)。
        完全に削除した印(mem_deletions)は残す(原文がもう無いので、作り直しても戻らない)。
        """
        out: dict[str, int] = {}
        tables = (
            "episodes",
            "facts",
            "memory_fts",
            "memory_jobs",
            "memory_embeddings",
            "mem_nodes",
            "mem_edges",
            "mem_aliases",
            "mem_revisions",
            "recall_traces",  # 参照履歴(消した記憶の ID しか指さなくなるため)
            "mem_proposals",  # 整理の提案(指す記憶が無くなる。作り直したら聞き直す)
            "mem_topics",  # 話題のまとまり(次の整理で作り直す)
            "mem_topic_members",
        )
        with self._tx() as c:
            for table in tables:
                out[table] = int(c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                c.execute(f"DELETE FROM {table}")
        return out

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._tx() as c:
            rows = c.execute(
                "SELECT * FROM memory_jobs ORDER BY rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def failed_jobs(self, limit: int = 100) -> list[dict[str, Any]]:
        """失敗した記憶づくり(新しい順)。記憶の窓の「不具合の記録」で見せる。"""
        with self._tx() as c:
            rows = c.execute(
                "SELECT * FROM memory_jobs WHERE status='failed' ORDER BY rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]


def _searched_summary(sources_json: str) -> str:
    """検索して答えた返答の、記憶づくり用の言い換え(中身のネットの話は渡さない)。"""
    try:
        data = json.loads(sources_json)
    except (TypeError, ValueError):
        data = {}
    if isinstance(data, dict) and data.get("tool_id") == "knowledge":
        names = "、".join(f"「{s.get('title')}」" for s in data.get("sources") or [])
        return f"(手元の資料{names}を見て、その内容をマスターに伝えた)"
    query = data.get("query") if isinstance(data, dict) else None
    if query:
        return f"(ネットで「{query}」を調べて、その結果をマスターに伝えた)"
    return "(マスターが渡したページを読んで、その内容をマスターに伝えた)"
