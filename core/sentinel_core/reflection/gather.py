"""手順1「読み返す」: その日の材料を DB から集めて、数字と返事の一覧にする(ADR 0129)。

ここは LLM を使わない(数秒で終わる)。集めるもの:
- マスターの発言とエヴァの返事(messages)。返事ごとに、直前の発言・その前の会話・直後の発言
- 返事ごとの時間・モデル・人格の指紋(turn_logs)
- 声かけと、その反応(proactive_logs)
- 気持ちと関係性の動き(affect_feelings・relationship_events)
- 道具の呼び出し(tool_calls)
- 「違う」「そうじゃない」など、返事の直後の訂正(言葉で見分ける)

返事の一覧(replies)は、手順3〜5(ぶれ・申し送り・学習データ)の材料になる。
"""

from __future__ import annotations

import sqlite3
import statistics
from collections import Counter
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# 返事の直後のマスターの発言が、これで始まっていたら「訂正」とみなす。
# 頭の言葉だけ見る(文の途中の「違う」は、ふつうの話にも出るため)
CORRECTION_HEADS = (
    "違う",
    "ちがう",
    "違います",
    "そうじゃな",
    "そうではな",
    "そういう意味じゃな",
    "そういうことじゃな",
    "いや違",
    "いや、違",
    "間違って",
    "まちがって",
)


def is_correction(text: str) -> bool:
    """マスターの発言が、直前の返事への訂正らしいか。"""
    head = text.strip().lstrip("「『(（").replace(" ", "")
    return head.startswith(CORRECTION_HEADS)


@dataclass
class ReplyItem:
    """エヴァの返事1つと、その前後。"""

    message_id: str
    session_id: str
    created_at: str
    reply: str
    user: str  # 直前のマスターの発言(声かけなど、直前に発言が無ければ空)
    context: list[dict[str, str]] = field(default_factory=list)  # user の前の会話(古い順)
    next_user: str | None = None  # 直後のマスターの発言(無ければ None)
    model: str | None = None
    persona_hash: str | None = None

    @property
    def corrected(self) -> bool:
        return self.next_user is not None and is_correction(self.next_user)


@dataclass
class Digest:
    stats: dict[str, Any]
    replies: list[ReplyItem]  # 新しい分(lookback の範囲)の返事だけ
    # その範囲で作られた出来事 {"id", "summary"}(古い順。振り返りの材料と、その日の線)
    episodes: list[dict[str, str]]


@contextmanager
def _connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(db_path)) as c:
        c.row_factory = sqlite3.Row
        yield c


def gather(
    db_path: Path,
    character_id: str | None,
    start: str | None,
    end: str,
    recent_from: str,
    context_turns: int = 2,
) -> Digest:
    """start〜end(UTC の ISO 文字列。start が None なら最初から)の材料を集める。

    数字は範囲全体で数え、返事の一覧は recent_from より新しい分だけにする
    (何日も振り返れなかったあと、古い返事まで審査すると時間が足りなくなるため)。
    """
    lo = start or "0000"
    with _connect(db_path) as c:
        msgs = c.execute(
            "SELECT id, session_id, role, content, created_at, model FROM messages "
            "WHERE character_id IS ? AND created_at >= ? AND created_at < ? "
            "AND role IN ('user','assistant') ORDER BY session_id, created_at, rowid",
            (character_id, lo, end),
        ).fetchall()
        logs = {
            r["message_id"]: r
            for r in c.execute(
                "SELECT message_id, model, persona_hash, total_ms, first_token_ms, error "
                "FROM turn_logs WHERE character_id IS ? AND started_at >= ? AND started_at < ?",
                (character_id, lo, end),
            )
        }
        stats = _stats(c, character_id, lo, end, msgs, list(logs.values()))
        episodes = [
            {"id": str(r["id"]), "summary": str(r["summary"])}
            for r in c.execute(
                "SELECT id, summary FROM episodes WHERE character_id IS ? AND status='active' "
                "AND kind IN ('normal','milestone') AND session_id NOT IN ('touch','reflection') "
                "AND ended_at >= ? AND ended_at < ? ORDER BY ended_at",
                (character_id, lo, end),
            )
        ]
    replies = _replies(msgs, logs, recent_from, context_turns)
    stats["corrections"] = sum(1 for r in replies if r.corrected)
    return Digest(stats=stats, replies=replies, episodes=episodes)


def _replies(
    msgs: list[sqlite3.Row],
    logs: dict[str, sqlite3.Row],
    recent_from: str,
    context_turns: int,
) -> list[ReplyItem]:
    """発言の並び(セッションごと・時刻順)から、返事ごとの前後を組み立てる。"""
    out: list[ReplyItem] = []
    by_session: dict[str, list[sqlite3.Row]] = {}
    for m in msgs:
        by_session.setdefault(m["session_id"], []).append(m)
    for rows in by_session.values():
        for i, m in enumerate(rows):
            if m["role"] != "assistant" or m["created_at"] < recent_from:
                continue
            user = ""
            ctx_end = i
            if i > 0 and rows[i - 1]["role"] == "user":
                user = str(rows[i - 1]["content"])
                ctx_end = i - 1
            # その前の会話を、往復の数(context_turns × 2 発言)まで
            ctx_rows = rows[max(0, ctx_end - context_turns * 2) : ctx_end]
            nxt = rows[i + 1] if i + 1 < len(rows) else None
            log = logs.get(m["id"])
            out.append(
                ReplyItem(
                    message_id=m["id"],
                    session_id=m["session_id"],
                    created_at=m["created_at"],
                    reply=str(m["content"]),
                    user=user,
                    context=[{"role": r["role"], "content": str(r["content"])} for r in ctx_rows],
                    next_user=str(nxt["content"]) if nxt and nxt["role"] == "user" else None,
                    model=(log["model"] if log else None) or m["model"],
                    persona_hash=log["persona_hash"] if log else None,
                )
            )
    out.sort(key=lambda r: r.created_at)
    return out


def _median(values: list[int]) -> int | None:
    return int(statistics.median(values)) if values else None


def _stats(
    c: sqlite3.Connection,
    character_id: str | None,
    lo: str,
    end: str,
    msgs: list[sqlite3.Row],
    logs: list[sqlite3.Row],
) -> dict[str, Any]:
    """範囲全体の数字。画面の「その夜の記録」と、後で見比べるための自己観測ログ。"""
    args = (character_id, lo, end)
    proactive = Counter(
        str(r["reaction"])
        for r in c.execute(
            "SELECT reaction FROM proactive_logs WHERE character_id IS ? "
            "AND created_at >= ? AND created_at < ?",
            args,
        )
    )
    feelings = Counter(
        str(r["kind"])
        for r in c.execute(
            "SELECT kind FROM affect_feelings WHERE character_id IS ? AND at >= ? AND at < ? "
            "AND status='active'",
            args,
        )
    )
    rel = c.execute(
        "SELECT COALESCE(SUM(d_trust),0) AS t, COALESCE(SUM(d_closeness),0) AS cl "
        "FROM relationship_events WHERE character_id IS ? AND at >= ? AND at < ? "
        "AND status='active'",
        args,
    ).fetchone()
    # 道具はセッションで絞る(tool_calls にキャラの列は無い)
    sessions = sorted({str(m["session_id"]) for m in msgs})
    tools: Counter[str] = Counter()
    if sessions:
        marks = ",".join("?" * len(sessions))
        tools = Counter(
            str(r["status"])
            for r in c.execute(
                f"SELECT status FROM tool_calls WHERE session_id IN ({marks}) "
                "AND started_at >= ? AND started_at < ?",
                (*sessions, lo, end),
            )
        )
    totals = [int(r["total_ms"]) for r in logs if r["total_ms"] is not None]
    firsts = [int(r["first_token_ms"]) for r in logs if r["first_token_ms"] is not None]
    return {
        "user_messages": sum(1 for m in msgs if m["role"] == "user"),
        "replies": sum(1 for m in msgs if m["role"] == "assistant"),
        "sessions": len(sessions),
        "reply_ms_median": _median(totals),
        "first_token_ms_median": _median(firsts),
        "errors": sum(1 for r in logs if r["error"]),
        "proactive": dict(proactive),
        "feelings": [{"kind": k, "n": n} for k, n in feelings.most_common(3)],
        "relationship": {
            "trust": round(float(rel["t"]), 3),
            "closeness": round(float(rel["cl"]), 3),
        },
        "tools": dict(tools),
    }
