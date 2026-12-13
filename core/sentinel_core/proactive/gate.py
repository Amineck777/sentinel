"""黙る決まり・回数と間隔(ADR 0124、設計書「うるさくしない決まり」)。計算だけ。

きっかけの候補(triggers.py)と今の状態から、「話す候補1つ」か「黙る理由」を返す。
理由は画面の「声かけの様子」と記録に出して、なぜ黙っているのかを後から追えるようにする。

決まりの順番(上から見て、当たったところで黙る):
  1. 声かけがオフ / 量が「切る」              → リマインダーだけ通す
  2. 返事を作っている・承認待ち               → 全部待つ(リマインダーも次の見回りまで)
  3. 静かな時間帯                            → リマインダーだけ
  4. 会話のあと after_chat_quiet_min 分      → リマインダーだけ
  5. 「あとで」「静かにして」の間             → リマインダーだけ
  6. 全画面のアプリが前にある                → リマインダーだけ
  7. アバター窓を隠している                  → リマインダーと予定だけ(PR5 で Windows の通知に出す)
  8. 席を外している                          → リマインダーだけ
  9. 最短の間隔(無視が続くと 2 倍ずつ延びる) → リマインダーだけ
 10. 1日の上限 / そのきっかけが今日2回続けて無視された / 気持ちのきっかけの上限
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sentinel_core.proactive.config import ProactiveConfig, Volume
from sentinel_core.proactive.presence import PresenceView
from sentinel_core.proactive.triggers import Candidate, in_quiet

# どんなときでも鳴らすきっかけ(マスターが自分で頼んだもの)
ALWAYS = frozenset({"reminder"})
# アバター窓を隠していても知らせるきっかけ
WHEN_HIDDEN = frozenset({"reminder", "plan"})


@dataclass(frozen=True)
class GateState:
    now: datetime
    cfg: ProactiveConfig
    enabled: bool  # 歯車の「自分から話しかける」
    volume: Volume
    quiet: tuple[int, int]
    fullscreen_quiet: bool
    presence: PresenceView
    busy: bool  # 返事を作っている・承認の返事待ち
    last_user_at: datetime | None
    snoozed_until: datetime | None
    last_spoken_at: datetime | None  # 最後の声かけ(リマインダーは数えない)
    ignored_in_row: int  # 直近の声かけが何回続けて無視されたか
    today_count: int  # 今日の声かけの回数(リマインダーは数えない)
    today_feeling: int  # 今日の「気持ち」のきっかけの回数
    muted: frozenset[str]  # 今日は使わないきっかけ(2回続けて無視された)
    trigger_on: frozenset[str]  # 歯車でオンになっている種類


@dataclass(frozen=True)
class Verdict:
    candidate: Candidate | None
    reason: str  # 話すなら "ok"、黙るならその理由(画面と記録に出す)


def interval_minutes(s: GateState) -> float:
    """次の声かけまでの最短の間隔。無視が続くと 2 倍ずつ、backoff_max 倍まで延ばす。"""
    factor = min(2.0**s.ignored_in_row, s.cfg.backoff_max)
    return s.volume.min_interval_min * factor


def next_allowed_at(s: GateState) -> datetime | None:
    if s.last_spoken_at is None:
        return None
    return s.last_spoken_at + timedelta(minutes=interval_minutes(s))


def decide(cands: list[Candidate], s: GateState) -> Verdict:
    """候補から話すもの1つを選ぶ。どれも通らなければ、最初に当たった黙る理由を返す。"""
    pool = [c for c in cands if c.kind in s.trigger_on]
    if not pool:
        return Verdict(None, "no_trigger")
    if s.busy:
        return Verdict(None, "busy")

    reason = _quiet_reason(s)
    if reason == "hidden":
        pool = [c for c in pool if c.trigger in WHEN_HIDDEN]
    elif reason:
        pool = [c for c in pool if c.trigger in ALWAYS]
    if not pool:
        return Verdict(None, reason or "no_trigger")

    # ここから先は、リマインダー以外の回数の決まり
    keep: list[Candidate] = []
    why = reason or ""
    for c in pool:
        if c.trigger in ALWAYS:
            keep.append(c)
            continue
        if c.trigger in s.muted:
            why = why or "muted"
            continue
        if c.trigger == "feeling" and s.today_feeling >= s.volume.feeling_max:
            why = why or "feeling_limit"
            continue
        keep.append(c)
    others = [c for c in keep if c.trigger not in ALWAYS]
    if others:
        allowed = next_allowed_at(s)
        if allowed is not None and s.now < allowed:
            keep = [c for c in keep if c.trigger in ALWAYS]
            why = why or "interval"
        elif s.today_count >= s.volume.daily_max:
            keep = [c for c in keep if c.trigger in ALWAYS]
            why = why or "daily_max"
    if not keep:
        return Verdict(None, why or "no_trigger")
    best = max(keep, key=lambda c: c.priority)
    return Verdict(best, "ok")


def _quiet_reason(s: GateState) -> str | None:
    """きっかけがあっても黙るとき(決まりの 1・3〜8)。リマインダーはどれでも通す。"""
    if not s.enabled or s.volume.daily_max == 0:
        return "off"
    if in_quiet(s.now, s.quiet):
        return "quiet_hours"
    if s.last_user_at is not None and s.now - s.last_user_at < timedelta(
        minutes=s.cfg.after_chat_quiet_min
    ):
        return "after_chat"
    if s.snoozed_until is not None and s.now < s.snoozed_until:
        return "snoozed"
    p = s.presence
    if p.known and p.fullscreen and s.fullscreen_quiet:
        return "fullscreen"
    if p.known and p.idle_min >= s.cfg.away_min:
        return "away"
    if p.known and not p.avatar_visible:
        return "hidden"
    return None
