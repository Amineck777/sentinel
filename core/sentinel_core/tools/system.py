"""タイマーと PC の様子を見る道具(ADR 0123 PR5)。

| 道具 | 危険度 | 承認の既定 |
| system.set_timer | write | 聞かない(時間が来たらエヴァが知らせるだけで、何も変えない) |
| system.get_info | read | 要らない(日時・電池・CPU・メモリ・ディスクの空き) |

タイマーはコアの中の asyncio のタスクで数える。コアを閉じると消える(覚えておく仕組みは
FUTURE_IDEAS: 起動し直しても残るタイマー・決まった時刻のアラーム)。
時間が来たら on_fire(app.py が入れる係)を呼び、エヴァの声と吹き出しで知らせる。
"""

from __future__ import annotations

import asyncio
import logging
import platform
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sentinel_core.tools.base import ApprovalLevel, Risk, ToolContext, ToolResult, ToolSpec

log = logging.getLogger("sentinel.tools.timer")

MAX_MINUTES = 24 * 60  # かけられるのは 24 時間まで
MAX_TIMERS = 10  # 同時に動かせるタイマーの数
LABEL_MAX_CHARS = 40
WEEKDAYS = "月火水木金土日"


@dataclass
class Timer:
    """動いているタイマー1つ。"""

    id: str
    label: str
    seconds: float
    due_at: datetime
    session_id: str | None = None
    task: asyncio.Task[None] | None = field(default=None, repr=False)

    def view(self, now: datetime) -> dict[str, Any]:
        """画面(歯車の「道具」)に出す形。"""
        return {
            "id": self.id,
            "label": self.label,
            "due_at": self.due_at.isoformat(timespec="seconds"),
            "seconds_left": max(0, int((self.due_at - now).total_seconds())),
        }


# 時間が来たときの係: (タイマー) → 知らせ終わるまで
OnFire = Callable[[Timer], Awaitable[None]]


def describe_span(seconds: float) -> str:
    """秒を「3分」「1時間30分」「30秒」のような言い方にする(セリフと承認の文に使う)。"""
    total = max(1, round(seconds))
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    parts = []
    if h:
        parts.append(f"{h}時間")
    if m:
        parts.append(f"{m}分")
    if s and not h:
        parts.append(f"{s}秒")
    return "".join(parts)


class TimerManager:
    """タイマーを数える係。時間が来たら on_fire を呼ぶ。"""

    def __init__(self, now: Callable[[], datetime] = datetime.now) -> None:
        self._timers: dict[str, Timer] = {}
        self._on_fire: OnFire | None = None
        self._now = now

    def attach(self, on_fire: OnFire) -> None:
        self._on_fire = on_fire

    def start(self, seconds: float, label: str = "", session_id: str | None = None) -> Timer:
        """タイマーをかける。長さや数が決まりを超えたら ValueError。"""
        if not 0 < seconds <= MAX_MINUTES * 60:
            raise ValueError("タイマーは 24 時間までです(1秒より長く)")
        if len(self._timers) >= MAX_TIMERS:
            raise ValueError(f"タイマーは同時に {MAX_TIMERS} 個までです")
        label = " ".join(label.split())[:LABEL_MAX_CHARS]
        timer = Timer(
            id=uuid.uuid4().hex[:12],
            label=label,
            seconds=seconds,
            due_at=self._now() + timedelta(seconds=seconds),
            session_id=session_id,
        )
        timer.task = asyncio.get_running_loop().create_task(self._wait(timer))
        self._timers[timer.id] = timer
        return timer

    def list(self) -> list[dict[str, Any]]:
        now = self._now()
        return [t.view(now) for t in sorted(self._timers.values(), key=lambda t: t.due_at)]

    def cancel(self, timer_id: str) -> bool:
        timer = self._timers.pop(timer_id, None)
        if timer is None:
            return False
        if timer.task:
            timer.task.cancel()
        return True

    def cancel_all(self) -> None:
        """コアを閉じるときに呼ぶ(動いたままのタスクを残さない)。"""
        for tid in list(self._timers):
            self.cancel(tid)

    async def _wait(self, timer: Timer) -> None:
        await asyncio.sleep(timer.seconds)
        self._timers.pop(timer.id, None)
        if self._on_fire is None:
            return
        try:
            await self._on_fire(timer)
        except Exception:  # 知らせ方の不具合で、ほかのタイマーを止めない
            log.exception("タイマーの知らせに失敗しました")


SET_TIMER_SPEC = ToolSpec(
    id="system.set_timer",
    description="タイマーをかける。時間が来たらエヴァが知らせる",
    parameters={
        "type": "object",
        "properties": {
            "minutes": {
                "type": "number",
                "description": "何分後に知らせるか(30秒なら 0.5、24時間=1440 まで)",
            },
            "label": {
                "type": "string",
                "description": "何のタイマーか(「お茶」「会議」など。無ければ空)",
                "maxLength": LABEL_MAX_CHARS,
            },
        },
        "required": ["minutes"],
    },
    risk=Risk.WRITE,
    approval=ApprovalLevel.NEVER,
    summary="{minutes}分のタイマーをかけます",
)
GET_INFO_SPEC = ToolSpec(
    id="system.get_info",
    description="今の日時・曜日と、PC の電池・CPU・メモリ・ディスクの空きを調べる",
    parameters={"type": "object", "properties": {}},
)


class SetTimerTool:
    def __init__(self, timers: TimerManager) -> None:
        self._timers = timers

    @property
    def spec(self) -> ToolSpec:
        return SET_TIMER_SPEC

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        try:
            minutes = float(args.get("minutes") or 0)
        except (TypeError, ValueError):
            minutes = 0
        label = str(args.get("label") or "")
        try:
            timer = self._timers.start(minutes * 60, label, ctx.session_id)
        except ValueError as e:
            return ToolResult(ok=False, error=str(e), summary={"minutes": minutes})
        span = describe_span(timer.seconds)
        what = f"「{timer.label}」の" if timer.label else ""
        return ToolResult(
            ok=True,
            data={
                "text": f"{span}後({timer.due_at:%H:%M})に{what}タイマーをかけました",
                "timer_id": timer.id,
            },
            summary={"minutes": minutes, "label": timer.label, "timer_id": timer.id},
        )


def system_info(now: datetime | None = None) -> dict[str, Any]:
    """日時と PC の様子。psutil が読めない項目は入れない(仮想環境などで電池が無いなど)。"""
    now = now or datetime.now()
    info: dict[str, Any] = {
        "日時": f"{now:%Y年%m月%d日}({WEEKDAYS[now.weekday()]}) {now:%H:%M}",
        "OS": f"{platform.system()} {platform.release()}",
    }
    try:
        import psutil  # type: ignore[import-untyped]

        battery = psutil.sensors_battery()
        if battery is not None:
            plug = "充電中" if battery.power_plugged else "電池で動作中"
            info["電池"] = f"{round(battery.percent)}%({plug})"
        info["CPU"] = f"{psutil.cpu_percent(interval=0.2):.0f}% 使用"
        mem = psutil.virtual_memory()
        info["メモリ"] = (
            f"{mem.percent:.0f}% 使用({mem.used / 2**30:.1f} / {mem.total / 2**30:.1f} GB)"
        )
        disk = psutil.disk_usage(str(Path.home().anchor or Path.home()))
        info["ディスクの空き"] = f"{disk.free / 2**30:.0f} GB({Path.home().anchor or '/'})"
    except Exception:  # psutil が無い・読めない環境でも日時は答える
        log.debug("PC の様子を読めませんでした", exc_info=True)
    return info


class GetInfoTool:
    def __init__(self, now: Callable[[], datetime] = datetime.now) -> None:
        self._now = now

    @property
    def spec(self) -> ToolSpec:
        return GET_INFO_SPEC

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        # CPU の使用率は 0.2 秒測るので、会話を止めないよう別スレッドで読む
        info = await asyncio.to_thread(system_info, self._now())
        text = "\n".join(f"{k}: {v}" for k, v in info.items())
        return ToolResult(ok=True, data={"text": text}, summary=info)
