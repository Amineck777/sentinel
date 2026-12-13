"""きっかけ探し(ADR 0124)。「なぜ今話すのか」の候補を作る。計算だけで DB にも LLM にも触らない。

PR1 では時計と様子だけで決まる4つ(一日のはじめ・終わり、戻ってきた、長く作業している)を作る。
予定・話の続き・気持ち(PR4)、リマインダー(PR5)は、同じ Candidate の形で足していく。

どの候補も key を持つ。key は「同じ声かけを二度しない」ための名前で、声かけの記録(log.py)に残る。
例: day_start:2026-12-13 は、その日のはじめの挨拶を1回だけにする。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sentinel_core.emotion.engine.base import to_iso
from sentinel_core.proactive.config import ProactiveConfig
from sentinel_core.proactive.lines import describe_minutes
from sentinel_core.proactive.presence import PresenceView

# 強さ(優先度)。大きいほど先に選ばれる(設計書「きっかけ」の表)
PRIORITY: dict[str, int] = {
    "reminder": 100,
    "plan": 80,
    "day_start": 60,
    "welcome_back": 50,
    "day_end": 50,
    "long_work": 30,
    "follow_up": 20,
    "feeling": 10,
}
# 細かいきっかけ → 歯車でオンオフする種類(day_start と day_end は「一日のはじめ・終わり」でまとめる)
KIND_OF: dict[str, str] = {"day_start": "day", "day_end": "day"}
# 戻ってきた知らせを「今のこと」として扱う分数(これより古い戻りでは「おかえり」と言わない)
RETURN_FRESH_MIN = 10
# これ以上離れていたら「〇時間ぶりですね」と長さも言う
LONG_AWAY_MIN = 120


@dataclass(frozen=True)
class Candidate:
    trigger: str  # 細かいきっかけ(day_start / welcome_back など)
    key: str  # 同じ声かけを二度しないための名前
    line_key: str  # 決まったセリフの鍵(lines.py)
    summary: str = ""  # セリフの {summary} に入れる中身
    info: dict[str, Any] = field(default_factory=dict)  # 言葉づくり(PR3)に渡す材料

    @property
    def kind(self) -> str:
        return KIND_OF.get(self.trigger, self.trigger)

    @property
    def priority(self) -> int:
        return PRIORITY.get(self.trigger, 0)


@dataclass(frozen=True)
class TriggerContext:
    now: datetime  # 今(タイムゾーン付き)
    presence: PresenceView
    quiet: tuple[int, int]  # 静かな時間帯(0時からの分数)
    used_keys: frozenset[str]  # もう使った key(今日の分)
    last_talk_at: datetime | None  # このキャラと最後に話した時刻(どちらの発言でも)
    last_user_at: datetime | None  # マスターが最後に話しかけた時刻
    cfg: ProactiveConfig


def minute_of_day(t: datetime) -> int:
    local = t.astimezone()
    return local.hour * 60 + local.minute


def in_quiet(t: datetime, quiet: tuple[int, int]) -> bool:
    """静かな時間帯の中か。始まりと終わりが同じなら、静かな時間帯は無い。"""
    start, end = quiet
    m = minute_of_day(t)
    if start == end:
        return False
    if start < end:
        return start <= m < end
    return m >= start or m < end  # 23:00〜7:00 のように日をまたぐとき


def day_begin(t: datetime, quiet: tuple[int, int]) -> datetime:
    """「今日」の始まり。静かな時間帯の終わり(朝)で日を区切る(夜中の1時は前の日の続き)。"""
    local = t.astimezone()
    start, end = quiet
    edge = end if start != end else 0
    begin = local.replace(hour=edge // 60, minute=edge % 60, second=0, microsecond=0)
    return begin if begin <= local else begin - timedelta(days=1)


def present(ctx: TriggerContext) -> bool:
    """マスターが PC の前にいそうか。シェルの知らせが無いときは、最近チャットしたかで見る。"""
    p = ctx.presence
    if p.known:
        return p.idle_min < ctx.cfg.away_min
    return ctx.last_user_at is not None and ctx.now - ctx.last_user_at < timedelta(
        minutes=ctx.cfg.welcome_back_min
    )


def find(ctx: TriggerContext) -> list[Candidate]:
    """今あるきっかけを全部挙げる(選ぶのは gate.py)。静かな時間帯かどうかは gate が見る。"""
    found = [c for c in (_day_start(ctx), _day_end(ctx), _welcome_back(ctx), _long_work(ctx)) if c]
    return [c for c in found if c.key not in ctx.used_keys]


def _date(ctx: TriggerContext) -> str:
    return day_begin(ctx.now, ctx.quiet).strftime("%Y-%m-%d")


def _day_start(ctx: TriggerContext) -> Candidate | None:
    """その日はじめて PC の前にいるのを見かけたら「おはようございます」。

    今日すでに話していれば(起動のときの挨拶も含む)言わない。
    """
    if not present(ctx) or in_quiet(ctx.now, ctx.quiet):
        return None
    begin = day_begin(ctx.now, ctx.quiet)
    if ctx.last_talk_at is not None and ctx.last_talk_at >= begin:
        return None
    return Candidate("day_start", f"day_start:{_date(ctx)}", "proactive_day_start")


def _day_end(ctx: TriggerContext) -> Candidate | None:
    """静かな時間帯に入る day_end_lead_min 分前から、まだ PC の前にいれば「そろそろお休みに」。"""
    start, end = ctx.quiet
    if start == end or not present(ctx):
        return None
    until = (start - minute_of_day(ctx.now)) % (24 * 60)
    if not 0 < until <= ctx.cfg.day_end_lead_min:
        return None
    return Candidate("day_end", f"day_end:{_date(ctx)}", "proactive_day_end")


def _welcome_back(ctx: TriggerContext) -> Candidate | None:
    """welcome_back_min 分以上離れて戻ってきたら「おかえりなさいませ」。

    夜をまたいで戻ってきたときは「おはよう」(day_start)に任せる。
    """
    r = ctx.presence.last_return
    if r is None or r.away_min < ctx.cfg.welcome_back_min or not present(ctx):
        return None
    if ctx.now - r.at > timedelta(minutes=RETURN_FRESH_MIN):
        return None
    if r.at - timedelta(minutes=r.away_min) < day_begin(ctx.now, ctx.quiet) <= r.at:
        return None
    long = r.away_min >= LONG_AWAY_MIN
    return Candidate(
        "welcome_back",
        f"welcome_back:{to_iso(r.at)}",
        "proactive_welcome_back_long" if long else "proactive_welcome_back",
        summary=describe_minutes(r.away_min) if long else "",
        info={"away_min": round(r.away_min)},
    )


def _long_work(ctx: TriggerContext) -> Candidate | None:
    """休まず long_work_min 分操作が続いたら、休憩をすすめる(続いている間に1回だけ)。"""
    since = ctx.presence.active_since
    if not ctx.presence.known or since is None:
        return None
    worked = (ctx.now - since).total_seconds() / 60
    if worked < ctx.cfg.long_work_min:
        return None
    return Candidate(
        "long_work",
        f"long_work:{to_iso(since)}",
        "proactive_long_work",
        summary=describe_minutes(worked),
        info={"worked_min": round(worked)},
    )
