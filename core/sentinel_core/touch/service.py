"""触れ合いの係(アバターに触れる機能。設計 v0.1・ADR 0120)。

アバター窓が「どこを・どう触ったか」を(チャット窓を通して)送ってくると、ここで
  1. 連打の段階を数える(直近 60 秒のタッチの回数)
  2. Pack の touch.yaml から、段階・今の気持ち・部位 × 押し方でセリフを1つ選ぶ
  3. 疑似感情に気持ちを起こし、撫でならオキシトシンを少し上げる(1日の上限つき)
  4. ときどき(2割・2分に1回まで)LLM に一言を作らせ、間に合えば固定のセリフと差し替える(PR3)
  5. 声がオンなら、確定したほうのセリフを読み上げる
を行い、セリフと表情を返す。表情と小さな動きはアバター窓がすぐ出しているので、
ここが返す表情は「連打・拗ね」のように、窓だけでは決められないときだけ。

会話の履歴には残さない(設計 v0.1 で決定)。触れた1回ずつは touch_log に書き、
前の日の分を1日1件の出来事にまとめる(touch/log.py。PR4)。
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import sqlite3
import time
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sentinel_core.character.registry import CharacterRegistry
from sentinel_core.emotion.engine import AffectEngine
from sentinel_core.emotion.engine.base import to_iso
from sentinel_core.events import EventHub
from sentinel_core.touch.lines import DEFAULT_LINES, TouchLines
from sentinel_core.touch.log import TouchLog
from sentinel_core.tts.service import SpeechService

log = logging.getLogger("sentinel.touch")

# 胸・お腹・腰・脚。触れると驚いて照れる部位(断りはしない。2026-12-01 決定)
INTIMATE = frozenset({"chest", "belly", "hip", "leg"})
# 撫でを受け付ける部位
STROKEABLE = frozenset({"head", "hair"})
# 「気持ちがある」とみなす強さ(これより弱い気持ちではセリフを差し替えない)
MOOD_MIN = 0.3
# 連打の段階
NORMAL, TICKLISH, ENOUGH = "normal", "ticklish", "enough"


@dataclass(frozen=True)
class TouchConfig:
    """設定の touch: 節(settings.py の DEFAULTS。意味は MAINTENANCE.md「アバターに触れる」)。"""

    repeat_window_sec: float = 60
    ticklish_count: int = 4
    enough_count: int = 7
    enough_quiet_sec: float = 60
    stroke_oxytocin: float = 0.05
    stroke_oxytocin_half_life_min: float = 60
    oxytocin_daily_max: float = 0.2
    relief_after_strokes: int = 5
    # ときどき LLM の一言(PR3)
    llm_probability: float = 0.2
    llm_cooldown_sec: float = 120
    llm_wait_sec: float = 4
    llm_max_chars: int = 40
    # 記憶への残し方(PR4)
    log_keep_days: int = 30
    summary_importance: float = 0.2

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> TouchConfig:
        return cls(
            repeat_window_sec=float(d["repeat_window_sec"]),
            ticklish_count=int(d["ticklish_count"]),
            enough_count=int(d["enough_count"]),
            enough_quiet_sec=float(d["enough_quiet_sec"]),
            stroke_oxytocin=float(d["stroke_oxytocin"]),
            stroke_oxytocin_half_life_min=float(d["stroke_oxytocin_half_life_min"]),
            oxytocin_daily_max=float(d["oxytocin_daily_max"]),
            relief_after_strokes=int(d["relief_after_strokes"]),
            llm_probability=float(d["llm_probability"]),
            llm_cooldown_sec=float(d["llm_cooldown_sec"]),
            llm_wait_sec=float(d["llm_wait_sec"]),
            llm_max_chars=int(d["llm_max_chars"]),
            log_keep_days=int(d["log_keep_days"]),
            summary_importance=float(d["summary_importance"]),
        )


@dataclass(frozen=True)
class Touch:
    """アバター窓から届いた触れ合い1回。"""

    part: str
    gesture: str  # tap / stroke / hold
    strokes: int = 0  # 撫での往復(向きが変わった回数)
    held_ms: int = 0
    woke: bool = False  # 居眠り中に触れて起こしたか
    speaking: bool = False  # いま話している・返事を作っている最中か(セリフで遮らない)
    # 歯車の設定(PR4)。voice: セリフを読み上げるか / llm: ときどき LLM の一言を使うか
    voice: bool = True
    llm: bool = True


@dataclass
class TouchResult:
    """返すもの。line は吹き出しのセリフ(None なら黙って表情だけ)。"""

    line: str | None = None
    # アバターに重ねる表情(コアの感情の名前。expression.py)。None ならアバター窓の表の表情のまま
    face: str | None = None
    stage: str = NORMAL
    spoke: bool = False  # 声で読み上げたか(読み上げたなら、吹き出しは声と一緒に出る)
    # LLM の一言を作っている(間に合えば WS の touch_reply で差し替えが届く)
    llm_pending: bool = False
    feelings: list[str] = field(default_factory=list)  # 起こした気持ち(テスト・ログ用)

    def to_json(self) -> dict[str, Any]:
        return {
            "line": self.line,
            "face": self.face,
            "stage": self.stage,
            "spoke": self.spoke,
            "llm_pending": self.llm_pending,
        }


# 部位の日本語(気持ちの理由に書く)
_PART_WORDS = {
    "head": "頭",
    "hair": "髪",
    "face": "頬",
    "shoulder": "肩",
    "arm": "腕",
    "hand": "手",
    "chest": "胸",
    "belly": "お腹",
    "hip": "腰",
    "leg": "脚",
    "body": "体",
}

# LLM への合図に使う、押し方ごとの言い方
_GESTURE_WORDS = {
    "tap": "{where}を指先で軽くつつきました",
    "stroke": "{where}をやさしく撫でています",
    "hold": "{where}にそっと手を置いています",
}
# 文の終わり(長すぎる一言をここで切る)
_SENTENCE_END = re.compile(r"[。!?！？…]")

# LLM に一言を作らせる関数: (合図, 待つ秒数) → (文, 感情) か None(ChatService.quick_line)
QuickLine = Callable[[str, float], Awaitable[tuple[str, str] | None]]


def touch_cue(t: Touch, stage: str, max_chars: int) -> str:
    """LLM に渡す合図(会話の履歴には保存しない。起動時の挨拶と同じ仕組み)。"""
    action = _GESTURE_WORDS.get(t.gesture, _GESTURE_WORDS["tap"]).format(
        where=_PART_WORDS.get(t.part, "体")
    )
    extra = ""
    if t.woke:
        extra = "あなたはうたた寝をしていて、今その手で起こされました。"
    elif stage == TICKLISH:
        extra = "さっきから何度もつついてきます。"
    return (
        f"(マスターが、あなたの{action}。{extra}"
        f"今の気持ちのまま、{max_chars}文字くらいの一言だけで反応してください。"
        "説明や括弧書きはせず、セリフだけを返してください。"
        "この括弧の文そのものには触れないでください)"
    )


def trim_line(text: str, max_chars: int) -> str:
    """LLM の一言を吹き出しに収まる長さにする。

    1行目だけ使い、かぎ括弧を外し、長ければ文の切れ目(無ければ途中)で切る。
    """
    line = text.strip().splitlines()[0].strip() if text.strip() else ""
    line = line.strip("「」『』\"' ")
    if len(line) <= max_chars:
        return line
    ends = [m.end() for m in _SENTENCE_END.finditer(line) if m.end() <= max_chars]
    if ends:
        return line[: ends[-1]]
    return line[: max_chars - 1] + "…"


class TouchService:
    def __init__(
        self,
        characters: CharacterRegistry,
        affect: AffectEngine | None,
        speech: SpeechService | None,
        db_path: Path,
        config: TouchConfig,
        *,
        is_busy: Callable[[], bool] = lambda: False,
        quick_line: QuickLine | None = None,
        hub: EventHub | None = None,
        touch_log: TouchLog | None = None,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
    ) -> None:
        """is_busy: 返事を生成中か(生成中はセリフを出さない)。clock は秒(テストで進める)。
        quick_line・hub: ときどき LLM の一言を作って画面へ届ける(無ければ固定のセリフだけ)。
        touch_log: 触れた1回ずつを書く先(無ければ記録しない)"""
        self._characters = characters
        self._affect = affect
        self._speech = speech
        self._db_path = db_path
        self._cfg = config
        self._is_busy = is_busy
        self._clock = clock
        self._rng = rng or random.Random()
        # キャラごとの、直近のタッチの時刻(連打を数える)
        self._taps: dict[str, deque[float]] = {}
        self._quiet_until: dict[str, float] = {}
        self._last_line: dict[str, str] = {}
        # 直前に胸・お腹・腰・脚に触れた時刻(続けて触れたかを見る)
        self._last_intimate: dict[str, float] = {}
        # 今日撫でられた回数(安心に移るため)。日付が変わったら数え直す
        self._strokes_today: dict[str, tuple[str, int]] = {}
        self._quick_line = quick_line
        self._hub = hub
        self._log = touch_log
        self._last_llm: dict[str, float] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    def handle(self, t: Touch, session_id: str | None = None) -> TouchResult:
        cid = self._characters.active_id
        pack = self._characters.active_pack()
        if pack is None or not cid:
            # 汎用モード(キャラなし): セリフも気持ちも無し。アバター窓の表情と動きだけ
            return TouchResult()
        now = self._clock()
        stage = self._stage(cid, t, now)
        result = TouchResult(stage=stage)
        current = self._current_feelings(cid)

        # 1) セリフを選ぶ
        lines = pack.touch or DEFAULT_LINES
        result.line, result.face = self._choose(cid, lines, t, stage, current, now)
        if t.speaking or self._is_busy():
            result.line = None  # 話している最中・返事を作っている最中は遮らない

        # 2) 疑似感情
        result.feelings = self._feel(cid, t, stage, now)

        # 3) ときどき LLM の一言。固定のセリフはすぐ返し、間に合えば後から差し替える
        if result.line and t.llm and self._want_llm(cid, now):
            self._last_llm[cid] = now
            result.llm_pending = True
            self._spawn(self._llm_line(t, stage, result.line, result.face, session_id))

        # 4) 声(LLM の一言を待つときは、確定してから読む)
        if result.line and not result.llm_pending:
            result.spoke = t.voice and self._say(result.line, result.face, session_id)
        if result.line:
            self._last_line[cid] = result.line

        # 5) 記録(前の日の分のまとめもここで進む)。書けなくても反応は止めない
        if self._log is not None:
            try:
                self._log.add(cid, t.part, t.gesture, t.strokes, stage)
            except Exception:
                log.exception("触れ合いを記録できませんでした(反応は続けます)")
        return result

    # --- ときどき LLM の一言(PR3) ---

    def _want_llm(self, cid: str, now: float) -> bool:
        if self._quick_line is None or self._hub is None:
            return False
        if now - self._last_llm.get(cid, -1e9) < self._cfg.llm_cooldown_sec:
            return False
        return self._rng.random() < self._cfg.llm_probability

    def _spawn(self, coro: Coroutine[Any, Any, None]) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _llm_line(
        self, t: Touch, stage: str, fixed: str, face: str | None, session_id: str | None
    ) -> None:
        """LLM の一言を待ち、間に合えば画面へ差し替えを送る。どちらにしても確定したほうを読む。"""
        assert self._quick_line is not None and self._hub is not None
        cue = touch_cue(t, stage, self._cfg.llm_max_chars)
        got = await self._quick_line(cue, self._cfg.llm_wait_sec)
        line = trim_line(got[0], self._cfg.llm_max_chars) if got else ""
        if not line or self._is_busy():
            # 間に合わなかった・空だった・その間に会話が始まった: 固定のセリフのまま
            if not self._is_busy() and t.voice:
                self._say(fixed, face, session_id)
            return
        assert got is not None
        cid = self._characters.active_id
        if cid:
            self._last_line[cid] = line
        spoke = t.voice and self._say(line, got[1], session_id)
        await self._hub.publish(
            {
                "type": "touch_reply",
                "session_id": session_id,
                "line": line,
                "face": got[1] if got[1] != "neutral" else None,
                "spoke": spoke,
            }
        )

    def _say(self, line: str, face: str | None, session_id: str | None) -> bool:
        """声がオンなら読み上げる。読み上げたら True。"""
        if not self._speech:
            return False
        utter = self._speech.begin(session_id or "touch")
        if not utter:
            return False
        utter.say(line, face or "neutral")
        utter.finish()
        return True

    # --- 連打 ---

    def _stage(self, cid: str, t: Touch, now: float) -> str:
        """直近のタッチの回数で段階を決める。撫で・長押しは数えない(何度撫でても嫌がらない)。"""
        q = self._taps.setdefault(cid, deque())
        while q and now - q[0] > self._cfg.repeat_window_sec:
            q.popleft()
        if t.gesture != "tap":
            return NORMAL
        q.append(now)
        if len(q) >= self._cfg.enough_count:
            return ENOUGH
        if len(q) >= self._cfg.ticklish_count:
            return TICKLISH
        return NORMAL

    # --- セリフ ---

    def _choose(
        self,
        cid: str,
        lines: TouchLines,
        t: Touch,
        stage: str,
        current: dict[str, float],
        now: float,
    ) -> tuple[str | None, str | None]:
        """(セリフ, 重ねる表情)。優先: 起こされた > 連打 > 断る部位 > 気持ち > 部位 × 押し方。"""
        if now < self._quiet_until.get(cid, 0):
            # 「もうそのくらいに」と言ったあとは、しばらく表情だけ
            return None, "angry" if t.gesture == "tap" else None
        if t.woke and t.gesture in ("stroke", "hold"):
            return self._pick(cid, lines.wake, DEFAULT_LINES.wake), None
        if stage == ENOUGH:
            self._quiet_until[cid] = now + self._cfg.enough_quiet_sec
            return self._pick(cid, lines.enough, DEFAULT_LINES.enough), "angry"
        if stage == TICKLISH:
            return self._pick(cid, lines.ticklish, DEFAULT_LINES.ticklish), "fun"
        if t.part in lines.refuse_parts:
            return self._pick(cid, lines.refusal, ["そちらはご遠慮ください"]), "surprised"
        sulky = max(current.get("sulk", 0), current.get("irritation", 0)) >= MOOD_MIN
        if sulky:
            return self._pick(cid, lines.mood.get("sulky", []), DEFAULT_LINES.mood["sulky"]), (
                "sorrow"
            )
        if t.gesture != "tap" and current.get("loneliness", 0) >= MOOD_MIN:
            lonely = lines.mood.get("lonely", [])
            return self._pick(cid, lonely, DEFAULT_LINES.mood["lonely"]), None
        gesture = t.gesture if t.part in STROKEABLE or t.gesture == "tap" else "tap"
        own = lines.for_part(gesture, t.part)
        return self._pick(cid, own, DEFAULT_LINES.for_part(gesture, t.part)), None

    def _pick(self, cid: str, own: list[str], fallback: list[str]) -> str | None:
        """Pack のセリフ(無ければ汎用の文)から1つ。直前と同じ文はなるべく避ける。"""
        pool = own or fallback
        if not pool:
            return None
        last = self._last_line.get(cid)
        fresh = [s for s in pool if s != last] or pool
        return self._rng.choice(fresh)

    # --- 疑似感情 ---

    def _current_feelings(self, cid: str) -> dict[str, float]:
        """今の気持ちの種類 → 強さ。疑似感情が無効なら空。"""
        if not self._affect:
            return {}
        try:
            snap = self._affect.snapshot(cid)
        except Exception:
            log.exception("今の気持ちを読めませんでした(気持ちを見ずに選びます)")
            return {}
        out: dict[str, float] = {}
        for f in (snap or {}).get("feelings", []):
            out[f["kind"]] = max(out.get(f["kind"], 0.0), float(f["intensity"]))
        return out

    def _feel(self, cid: str, t: Touch, stage: str, now: float) -> list[str]:
        """気持ちを起こす(設計 v0.1「疑似感情とのつながり」の表)。起こした種類を返す。"""
        if not self._affect:
            return []
        where = _PART_WORDS.get(t.part, "体")
        plan: list[tuple[str, float, str]] = []
        oxytocin = False
        if t.gesture in ("stroke", "hold") and t.part in STROKEABLE:
            n = self._count_stroke(cid)
            if n >= self._cfg.relief_after_strokes:
                plan.append(("relief", 0.2, f"マスターに{where}を撫でられた"))
            else:
                plan.append(("shy", 0.25, f"マスターに{where}を撫でられた"))
            oxytocin = True
        elif t.gesture == "tap":
            if stage == ENOUGH:
                plan.append(("irritation", 0.15, "マスターに何度もつつかれた"))
            elif t.part in INTIMATE:
                again = now - self._last_intimate.get(cid, -1e9) <= self._cfg.repeat_window_sec
                if again:
                    plan.append(("shy", 0.4, f"マスターにまた{where}を触られた"))
                else:
                    plan.append(("surprise", 0.2, f"マスターに急に{where}を触られた"))
                    plan.append(("shy", 0.3, f"マスターに{where}を触られた"))
                self._last_intimate[cid] = now
            elif t.part in ("head", "hair", "face", "hand"):
                plan.append(("joy", 0.1, f"マスターに{where}を触れられた"))
        made: list[str] = []
        try:
            for kind, strength, reason in plan:
                if self._affect.feel(cid, kind, strength, reason=reason, source="touch"):
                    made.append(kind)
            if oxytocin:
                self._pulse_oxytocin(cid)
        except Exception:
            log.exception("触れ合いの気持ちを記録できませんでした(反応は続けます)")
        return made

    def _count_stroke(self, cid: str) -> int:
        today = datetime.now().strftime("%Y-%m-%d")
        day, n = self._strokes_today.get(cid, (today, 0))
        n = n + 1 if day == today else 1
        self._strokes_today[cid] = (today, n)
        return n

    def _pulse_oxytocin(self, cid: str) -> None:
        """撫ででオキシトシンを少し上げる。今日の触れ合いからの合計が上限に届いていたら上げない。"""
        assert self._affect is not None
        room = self._cfg.oxytocin_daily_max - self._oxytocin_today(cid)
        amount = min(self._cfg.stroke_oxytocin, room)
        if amount <= 0:
            return
        self._affect.pulse(
            cid,
            "oxytocin",
            amount,
            source="touch",
            half_life_min=self._cfg.stroke_oxytocin_half_life_min,
        )

    def _oxytocin_today(self, cid: str) -> float:
        """今日(利用者の PC の日付)触れ合いから上げたオキシトシンの合計(効きやすさを掛けた後)。"""
        # 今日の 0 時(PC の時刻)。DB の時刻は UTC の文字列なので to_iso で合わせる
        since = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        with closing(sqlite3.connect(self._db_path)) as c:
            row = c.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM affect_pulses "
                "WHERE character_id = ? AND hormone = 'oxytocin' AND source = 'touch' "
                "AND status = 'active' AND at >= ?",
                (cid, to_iso(since)),
            ).fetchone()
        return float(row[0] or 0.0)
