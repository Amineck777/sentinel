"""リマインダー(ADR 0124 PR5。「明日7時に起こして」)。

タイマー(tools/system.py)はコアの中だけで数えるので、閉じると消える。
リマインダーは DB(版24 reminders)に残し、声かけの係(service.py)が見回りのたびに
「時刻を過ぎたもの」を探して知らせる。
コアを閉じていた間に過ぎたものは、次に起動したときに「お時間を過ぎておりました」と知らせる。

道具 system.set_reminder は、振り分け役(agent/tool_step.py)が「〇時に起こして」などから選ぶ。
日付は「今日 / 明日 / 明後日」だけを受け取り、コアが今日の日付から計算する
(小さなモデルに日付の計算をさせると間違えやすいため)。
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sentinel_core.db.values import new_id
from sentinel_core.emotion.engine.base import from_iso, to_iso
from sentinel_core.tools.base import ApprovalLevel, Risk, ToolContext, ToolResult, ToolSpec

LABEL_MAX_CHARS = 40
MAX_PENDING = 30  # 待っているリマインダーの数の上限
DAYS = {"今日": 0, "明日": 1, "明後日": 2}
_TIME = re.compile(r"^\s*([01]?\d|2[0-3])\s*[:：時]\s*([0-5]?\d)?\s*分?\s*$")


class ReminderStore:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._db_path)) as c, c:
            c.row_factory = sqlite3.Row
            yield c

    def add(
        self, cid: str | None, due_at: datetime, label: str, session_id: str | None = None
    ) -> dict[str, Any]:
        if len(self.pending(cid)) >= MAX_PENDING:
            raise ValueError(f"リマインダーは {MAX_PENDING} 件までです。古いものを消してください")
        rid = new_id()
        with self._connect() as c:
            c.execute(
                "INSERT INTO reminders(id,character_id,due_at,label,session_id,created_at,status)"
                " VALUES(?,?,?,?,?,?,'pending')",
                (rid, cid, to_iso(due_at), label[:LABEL_MAX_CHARS], session_id,
                 to_iso(datetime.now().astimezone())),
            )  # fmt: skip
        return {"id": rid, "due_at": to_iso(due_at), "label": label[:LABEL_MAX_CHARS]}

    def pending(self, cid: str | None) -> list[dict[str, Any]]:
        """まだ知らせていないもの(時刻の早い順)。"""
        with self._connect() as c:
            rows = c.execute(
                "SELECT id, due_at, label, created_at FROM reminders "
                "WHERE character_id IS ? AND status='pending' ORDER BY due_at",
                (cid,),
            ).fetchall()
        return [dict(r) for r in rows]

    def due(self, cid: str | None, now: datetime) -> list[dict[str, Any]]:
        """時刻を過ぎて、まだ知らせていないもの。"""
        return [r for r in self.pending(cid) if from_iso(r["due_at"]) <= now]

    def finish(self, rid: str, status: str, now: datetime) -> bool:
        """知らせた(done)・取り消した(cancelled)。まだ pending のものだけ変える。"""
        with self._connect() as c:
            cur = c.execute(
                "UPDATE reminders SET status=?, finished_at=? WHERE id=? AND status='pending'",
                (status, to_iso(now), rid),
            )
        return cur.rowcount > 0


def due_time(time_text: str, day: str | None, now: datetime) -> datetime:
    """「7:00」「19時30分」と「今日/明日/明後日」から、知らせる時刻を決める。

    day を省いたら、今日のその時刻がまだ先なら今日、過ぎていれば明日
    (夜に「7時に起こして」と言ったとき)。
    """
    m = _TIME.match(time_text or "")
    if not m:
        raise ValueError(f"時刻は「7:30」のように書いてください: {time_text!r}")
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    local = now.astimezone()
    base = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if day:
        if day not in DAYS:
            raise ValueError(f"日は {' / '.join(DAYS)} のどれかです: {day!r}")
        due = base + timedelta(days=DAYS[day])
        if due <= local:
            raise ValueError("その時刻はもう過ぎています")
        return due
    return base if base > local else base + timedelta(days=1)


SET_REMINDER_SPEC = ToolSpec(
    id="system.set_reminder",
    description=(
        "決まった時刻にエヴァから知らせる(「明日7時に起こして」「15時に会議と教えて」)。"
        "何分後・何時間後ならタイマーを使う"
    ),
    parameters={
        "type": "object",
        "properties": {
            "time": {
                "type": "string",
                "description": "知らせる時刻(24時間の HH:MM。例 07:00、15:30)",
            },
            "day": {
                "type": "string",
                "enum": list(DAYS),
                "description": "どの日か。言われていなければ省く(過ぎていれば明日になる)",
            },
            "label": {
                "type": "string",
                "description": "何の知らせか(「会議」「起床」など。無ければ空)",
                "maxLength": LABEL_MAX_CHARS,
            },
        },
        "required": ["time"],
    },
    risk=Risk.WRITE,
    approval=ApprovalLevel.NEVER,  # 時刻が来たら知らせるだけで、何も変えない(タイマーと同じ)
    summary="{time}にお知らせします",
)


class SetReminderTool:
    def __init__(
        self,
        store: ReminderStore,
        character_id: Callable[[], str | None],
        clock: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    ) -> None:
        self._store = store
        self._cid = character_id
        self._clock = clock

    @property
    def spec(self) -> ToolSpec:
        return SET_REMINDER_SPEC

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        label = str(args.get("label") or "").strip()
        try:
            due = due_time(str(args.get("time") or ""), args.get("day") or None, self._clock())
            saved = self._store.add(self._cid(), due, label, ctx.session_id)
        except ValueError as e:
            return ToolResult(ok=False, error=str(e), summary={"time": args.get("time")})
        local = due.astimezone()
        day = {0: "今日", 1: "明日", 2: "明後日"}.get(
            (local.date() - self._clock().astimezone().date()).days, f"{local:%m/%d}"
        )
        what = f"「{label}」を" if label else ""
        return ToolResult(
            ok=True,
            data={
                "text": f"{day}の{local:%H:%M}に{what}お知らせします",
                "reminder_id": saved["id"],
            },
            summary={
                "time": f"{local:%H:%M}",
                "day": day,
                "label": label,
                "reminder_id": saved["id"],
            },
        )
