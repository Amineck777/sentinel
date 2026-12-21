"""見回りの係(ADR 0124)。きっかけ探し・黙る決まり・記録をつないで、話すと決めたら届ける。

30秒ごと(tick_seconds)に Python の計算だけで見回り、LLM は呼ばない。話すと決めたときだけ
言葉づくり(composer.py)で LLM に1〜2文を頼み、間に合わない・崩れたら決まったセリフにする(PR3)。
言葉を作っている間にマスターが話しかけたら、声かけはやめる(会話を優先する)。

届け方: エヴァの発言として今の会話に保存し(次のターンの履歴に入る)、声がオンなら読み上げ、
画面へは WS の proactive で送る(チャットに残し、アバターの吹き出しにも出す)。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import unicodedata
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from typing import Any, Protocol

from sentinel_core.character.registry import CharacterRegistry
from sentinel_core.db import Store
from sentinel_core.emotion.engine.base import from_iso, to_iso
from sentinel_core.events import EventHub
from sentinel_core.proactive import gate, triggers
from sentinel_core.proactive.composer import Composed, QuickLine, compose
from sentinel_core.proactive.config import ProactiveConfig, ProactiveSettings
from sentinel_core.proactive.lines import proactive_line
from sentinel_core.proactive.log import ProactiveLog
from sentinel_core.proactive.presence import PresenceReport, PresenceTracker
from sentinel_core.proactive.reminders import ReminderStore
from sentinel_core.tts.service import SpeechService

log = logging.getLogger("sentinel.proactive")

# kv に保存する「あとで」の期限(再起動しても黙ったままにする)
SNOOZE_KEY = "proactive.snoozed_until"
# いつ言われても「しばらく黙って」とわかる言葉
_SNOOZE_ALWAYS = (
    "静かにして",
    "黙って",
    "だまって",
    "うるさい",
    "話しかけないで",
    "はなしかけないで",
)
# 声かけへの返事として言われたときだけ「あとで」とわかる言葉(ふだんの会話の「あとで」と分けるため)
_SNOOZE_REPLY = (
    "あとで",
    "後で",
    "今いい",
    "いまいい",
    "今はいい",
    "いまはいい",
    "静かに",
    "しずかに",
)
# これより長い文は、上の言葉を含んでいても「黙って」の合図とは見なさない
_SNOOZE_MAX_CHARS = 15


def local_now() -> datetime:
    return datetime.now().astimezone().replace(microsecond=0)


class _Chat(Protocol):
    def is_generating(self) -> bool: ...

    def current_session(self) -> str: ...


class _Approvals(Protocol):
    def pending(self) -> Any: ...


class _Affect(Protocol):
    def snapshot(self, character_id: str | None, name: str | None = None) -> Any: ...

    def feel(
        self, character_id: str, kind: str, strength: float, *, reason: str = "", source: str = ...
    ) -> Any: ...


# 声かけが無視されたときに起こす、ごく弱いさみしさ(論点⑦。言葉では責めない)
IGNORED_LONELINESS = 0.1


def snooze_word(content: str, *, replying: bool) -> bool:
    """「静かにして」「あとで」など、しばらく黙ってほしいという言葉か。"""
    text = unicodedata.normalize("NFKC", content).strip()
    if len(text) > _SNOOZE_MAX_CHARS:
        return False
    if any(w in text for w in _SNOOZE_ALWAYS):
        return True
    return replying and any(w in text for w in _SNOOZE_REPLY)


class ProactiveService:
    def __init__(
        self,
        store: Store,
        characters: CharacterRegistry,
        hub: EventHub,
        chat: _Chat,
        cfg: ProactiveConfig,
        *,
        speech: SpeechService | None = None,
        approvals: _Approvals | None = None,
        quick_line: QuickLine | None = None,
        plans: Callable[[str, str], list[dict[str, Any]]] | None = None,
        affect: _Affect | None = None,
        clock: Callable[[], datetime] = local_now,
    ) -> None:
        self._store = store
        self._characters = characters
        self._hub = hub
        self._chat = chat
        self._cfg = cfg
        self._speech = speech
        self._approvals = approvals
        self._quick_line = (
            quick_line  # 言葉づくり(ChatService.quick_line)。None なら決まったセリフだけ
        )
        self._plans = plans  # 記憶にある予定・約束を読む(LongTermStore.plan_facts)。PR4
        self._affect = affect  # 疑似感情。今の気持ちを読み、無視されたらさみしさを少し起こす。PR4
        self._user_turns = 0  # マスターが話しかけた回数(言葉づくりの間に話しかけられたかを見る)
        self._clock = clock
        self.settings = ProactiveSettings(store)
        self.log = ProactiveLog(store.path)
        self.reminders = ReminderStore(store.path)  # リマインダー(PR5)
        self._presence = PresenceTracker(cfg.away_min, cfg.presence_stale_min)
        self._task: asyncio.Task[None] | None = None
        self._last_reason = "starting"  # 最後の見回りで黙った理由(画面の様子に出す)
        # 昨夜の振り返りの文を返す関数(夜の振り返り。ADR 0129)。朝の挨拶で1回だけ触れてよい
        self._morning_note: Callable[[], str | None] | None = None

    # --- 起動と終了 ---

    def start(self) -> None:
        if self._task is None and self._cfg.tick_seconds > 0:
            self._task = asyncio.get_running_loop().create_task(self._loop())

    async def aclose(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        self._task = None

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self._cfg.tick_seconds)
            try:
                await self.tick()
            except Exception:  # 見回りの失敗でコアを落とさない(次の見回りでまた試す)
                log.exception("声かけの見回りで予期しないエラー")

    # --- 外からの知らせ ---

    def attach_morning_note(self, fn: Callable[[], str | None]) -> None:
        """昨夜の振り返りの文を返す関数をつなぐ(夜の振り返り。ADR 0129)。"""
        self._morning_note = fn

    def idle_minutes(self, now: datetime) -> float | None:
        """シェルの知らせから見た「最後に操作してから何分」。知らせが無い・古ければ None。

        夜の振り返り(ADR 0129)が「PC を触っていないか」を見るのに使う。
        """
        view = self._presence.view(now)
        return view.idle_min if view.known else None

    def on_presence(self, report: PresenceReport) -> None:
        """シェルからの様子(POST /v1/presence)。"""
        self._presence.update(report, self._clock())

    def on_user_turn(self, content: str) -> None:
        """マスターが話しかけた(ChatService.start_turn から)。返事か「黙って」かを記録する。"""
        now = self._clock()
        self._user_turns += 1
        self._presence.note_chat(now)
        cid = self._characters.active_id
        if cid is None:
            return
        replying = any(r["reaction"] == "pending" for r in self.log.recent(cid, 1))
        if snooze_word(content, replying=replying):
            self.snooze()
            return
        self.log.react(cid, "replied", now, within_min=self._cfg.ignore_wait_min)

    def snooze(self, minutes: float | None = None, log_id: str | None = None) -> datetime:
        """しばらく黙る(「あとで」「静かにして」)。直近の声かけは snoozed にする。期限を返す。"""
        now = self._clock()
        until = now + timedelta(minutes=minutes or self.settings.snooze_minutes())
        self._store.set_state(SNOOZE_KEY, to_iso(until))
        cid = self._characters.active_id
        if log_id:
            self.log.react_id(log_id, "snoozed", now)
        elif cid:
            self.log.react(cid, "snoozed", now, within_min=self._cfg.ignore_wait_min)
        return until

    def resume(self) -> None:
        """「あとで」を取り消す。"""
        self._store.set_state(SNOOZE_KEY, "")

    def snoozed_until(self) -> datetime | None:
        text = self._store.get_state(SNOOZE_KEY)
        if not text:
            return None
        try:
            return from_iso(text)
        except ValueError:
            return None

    # --- 見回り ---

    def _state(self, cid: str, now: datetime) -> tuple[triggers.TriggerContext, gate.GateState]:
        """今の状態を集める(DB を数回読むだけ。LLM は呼ばない)。"""
        quiet = self.settings.quiet_hours()
        begin = triggers.day_begin(now, quiet)
        today = self.log.since(cid, begin)
        spoken = [r for r in today if r["trigger"] != "reminder"]
        # 今日2回続けて無視されたきっかけは、今日はもう使わない
        muted: set[str] = set()
        by_trigger: dict[str, list[str]] = {}
        for r in spoken:
            by_trigger.setdefault(r["trigger"], []).append(r["reaction"])
        for trig, reactions in by_trigger.items():
            if reactions[-2:] == ["ignored", "ignored"]:
                muted.add(trig)
        last_any = self.log.recent(cid, 10)
        last_spoken = next(
            (r["created_at_dt"] for r in last_any if r["trigger"] != "reminder"), None
        )
        last_user = self._store.last_message_at(cid, role="user")
        presence = self._presence.view(now)
        ctx = triggers.TriggerContext(
            plans=tuple(self._read_plans(now)),
            reminders=tuple(
                r | {"due_at": from_iso(r["due_at"])} for r in self.reminders.due(cid, now)
            ),
            feelings=self._read_feelings(cid),
            now=now,
            presence=presence,
            quiet=quiet,
            used_keys=frozenset(r["key"] for r in today),
            last_talk_at=self._store.last_message_at(cid),
            last_user_at=last_user,
            cfg=self._cfg,
        )
        busy = self._chat.is_generating() or (
            self._approvals is not None and self._approvals.pending() is not None
        )
        state = gate.GateState(
            now=now,
            cfg=self._cfg,
            enabled=self.settings.enabled(),
            volume=self.settings.volume(),
            quiet=quiet,
            fullscreen_quiet=self.settings.fullscreen_quiet(),
            presence=presence,
            busy=busy,
            last_user_at=last_user,
            snoozed_until=self.snoozed_until(),
            last_spoken_at=last_spoken,
            ignored_in_row=self.log.ignored_in_row(cid),
            today_count=len(spoken),
            today_feeling=sum(1 for r in spoken if r["trigger"] == "feeling"),
            muted=frozenset(muted),
            trigger_on=frozenset(
                k for k in ("reminder", "plan", "welcome_back", "day", "long_work",
                            "follow_up", "feeling") if self.settings.trigger_on(k)
            ),
        )  # fmt: skip
        return ctx, state

    async def tick(self) -> dict[str, Any] | None:
        """見回り1回。話したらその知らせ(proactive イベントの中身)を返す。"""
        now = self._clock()
        ignored = self.log.sweep_ignored(now, self._cfg.ignore_wait_min)
        cid = self._characters.active_id
        if ignored and cid and self._affect is not None:
            # 返事がなかった。さみしさをごく弱く起こすだけで、言葉では責めない(論点⑦)
            try:
                self._affect.feel(
                    cid,
                    "loneliness",
                    IGNORED_LONELINESS,
                    reason="声をかけたが、返事がなかった",
                    source="proactive",
                )
            except Exception:
                log.exception("無視されたときの気持ちを記録できませんでした")
        if cid is None or self._characters.active_pack() is None:
            self._last_reason = "no_character"  # 汎用モードでは話しかけない
            return None
        ctx, state = self._state(cid, now)
        verdict = gate.decide(triggers.find(ctx), state)
        self._last_reason = verdict.reason
        if verdict.candidate is None:
            return None
        turns = self._user_turns
        words = await self._compose(verdict.candidate)
        # 言葉を作っている間に話しかけられた・返事を作り始めたら、声かけはやめる(会話を優先)
        if turns != self._user_turns or self._chat.is_generating():
            self._last_reason = "interrupted"
            return None
        return await self.deliver(verdict.candidate, words)

    def _read_plans(self, now: datetime) -> list[dict[str, Any]]:
        if self._plans is None:
            return []
        try:
            return self._plans(*triggers.plan_window(now))
        except Exception:  # 記憶が読めなくても、ほかのきっかけは続ける
            log.exception("予定の記憶を読めませんでした")
            return []

    def _read_feelings(self, cid: str) -> dict[str, float]:
        """今の気持ちの種類 → 強さ(触れ合いの係と同じ読み方)。疑似感情がオフなら空。"""
        if self._affect is None:
            return {}
        try:
            snap = self._affect.snapshot(cid)
        except Exception:
            log.exception("今の気持ちを読めませんでした")
            return {}
        out: dict[str, float] = {}
        for f in (snap or {}).get("feelings", []):
            out[f["kind"]] = max(out.get(f["kind"], 0.0), float(f["intensity"]))
        return out

    async def _compose(self, cand: triggers.Candidate) -> Composed:
        pack = self._characters.active_pack()
        if cand.trigger == "day_start" and self._morning_note is not None:
            # 朝の挨拶は一日1回なので、昨夜の振り返りに触れるのも1回だけになる
            try:
                note = self._morning_note()
            except Exception:  # 振り返りが読めなくても挨拶はする
                log.exception("昨夜の振り返りを読めませんでした")
                note = None
            if note:
                cand = replace(cand, info={**cand.info, "reflection": note})
        fixed = proactive_line(pack.lines if pack else None, cand.line_key, cand.summary)
        return await compose(
            cand,
            fixed,
            self._quick_line,
            now=self._clock(),
            quiet_start=self.settings.to_json()["quiet_start"],
            max_chars=self._cfg.max_chars,
            timeout=self._cfg.compose_timeout_s,
        )

    async def deliver(
        self,
        cand: triggers.Candidate,
        words: Composed | None = None,
        *,
        record: bool = True,
    ) -> dict[str, Any] | None:
        """声かけを1回届ける。words が無ければ決まったセリフ。record=False は「声かけを試す」。"""
        pack = self._characters.active_pack()
        cid = self._characters.active_id
        if pack is None or cid is None:
            return None
        now = self._clock()
        if words is None:
            words = Composed(
                proactive_line(pack.lines, cand.line_key, cand.summary), "neutral", "fixed"
            )
        line = words.line
        sid = self._chat.current_session()
        mid = self._store.add_message(sid, "assistant", line, character_id=cid)
        spoke = False
        if self._speech is not None:
            utter = self._speech.begin(sid)
            if utter:
                utter.say(line, words.face)
                utter.finish()
                spoke = True
        rid = cand.info.get("reminder_id")
        if record and rid:
            self.reminders.finish(str(rid), "done", now)  # 知らせたリマインダーは二度鳴らさない
        log_id = (
            self.log.add(
                cid, cand, line, source=words.source, now=now, session_id=sid, message_id=mid
            )
            if record
            else None
        )
        event = {
            "type": "proactive",
            "log_id": log_id,
            "trigger": cand.trigger,
            "line": line,
            "face": words.face,
            "source": words.source,
            "spoke": spoke,
            "session_id": sid,
            "message_id": mid,
            # アバター窓を隠しているときは、リマインダーと予定だけ Windows の通知でも出す(論点⑤)
            "notify": cand.trigger in gate.WHEN_HIDDEN and self._hidden(),
            "character_name": pack.display_name,  # 通知の題名
        }
        await self._hub.publish(event)
        log.info("声かけ: %s(%s)「%s」", cand.trigger, words.source, line)
        return event

    def _hidden(self) -> bool:
        p = self._presence.view(self._clock())
        return p.known and not p.avatar_visible

    async def try_now(self, trigger: str) -> dict[str, Any] | None:
        """歯車の「声かけを試す」。決まりを通さず、そのきっかけのセリフを今すぐ1回言う。"""
        samples = {
            "day_start": triggers.Candidate("day_start", "try", "proactive_day_start"),
            "day_end": triggers.Candidate("day_end", "try", "proactive_day_end"),
            "welcome_back": triggers.Candidate(
                "welcome_back",
                "try",
                "proactive_welcome_back_long",
                summary="2時間",
                info={"away_min": 120},
            ),
            "reminder": triggers.Candidate(
                "reminder",
                "try",
                "proactive_reminder",
                summary="会議",
                info={"reason": "会議の時刻です"},
            ),
            "long_work": triggers.Candidate(
                "long_work",
                "try",
                "proactive_long_work",
                summary="1時間半",
                info={"worked_min": 90},
            ),
        }
        cand = samples.get(trigger)
        if cand is None:
            raise ValueError(f"試せるきっかけは {' / '.join(samples)} です: {trigger!r}")
        return await self.deliver(cand, await self._compose(cand), record=False)

    def status(self) -> dict[str, Any]:
        """画面の「声かけの様子」(GET /v1/proactive)。"""
        now = self._clock()
        cid = self._characters.active_id
        out: dict[str, Any] = {
            "settings": self.settings.to_json(),
            "reason": self._last_reason,
            "presence": _presence_json(self._presence.view(now)),
            "snoozed_until": _iso(self.snoozed_until()),
        }
        if cid is None:
            return out | {"today_count": 0, "next_allowed_at": None, "recent": []}
        _, state = self._state(cid, now)
        recent = self.log.recent(cid, 10)
        return out | {
            "today_count": state.today_count,
            "daily_max": state.volume.daily_max,
            "ignored_in_row": state.ignored_in_row,
            "next_allowed_at": _iso(gate.next_allowed_at(state)),
            "recent": [{k: v for k, v in r.items() if k != "created_at_dt"} for r in recent],
        }


def _iso(t: datetime | None) -> str | None:
    return to_iso(t) if t else None


def _presence_json(p: Any) -> dict[str, Any]:
    d = asdict(p)
    d["active_since"] = _iso(p.active_since)
    d["last_return"] = (
        {"at": _iso(p.last_return.at), "away_min": round(p.last_return.away_min)}
        if p.last_return
        else None
    )
    return d
