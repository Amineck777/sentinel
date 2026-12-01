"""触れ合いの係(アバターに触れる機能。設計 v0.1・ADR 0120)。

アバター窓が「どこを・どう触ったか」を(チャット窓を通して)送ってくると、ここで
  1. 連打の段階を数える(直近 60 秒のタッチの回数)
  2. Pack の touch.yaml から、段階・今の気持ち・部位 × 押し方でセリフを1つ選ぶ
  3. 疑似感情に気持ちを起こし、撫でならオキシトシンを少し上げる(1日の上限つき)
  4. 声がオンなら読み上げる
を行い、セリフと表情を返す。表情と小さな動きはアバター窓がすぐ出しているので、
ここが返す表情は「連打・拗ね」のように、窓だけでは決められないときだけ。

会話の履歴には残さない(設計 v0.1 で決定)。記憶への残し方は PR4。
"""

from __future__ import annotations

import logging
import random
import sqlite3
import time
from collections import deque
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sentinel_core.character.registry import CharacterRegistry
from sentinel_core.emotion.engine import AffectEngine
from sentinel_core.emotion.engine.base import to_iso
from sentinel_core.touch.lines import DEFAULT_LINES, TouchLines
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


@dataclass
class TouchResult:
    """返すもの。line は吹き出しのセリフ(None なら黙って表情だけ)。"""

    line: str | None = None
    # アバターに重ねる表情(コアの感情の名前。expression.py)。None ならアバター窓の表の表情のまま
    face: str | None = None
    stage: str = NORMAL
    spoke: bool = False  # 声で読み上げたか(読み上げたなら、吹き出しは声と一緒に出る)
    feelings: list[str] = field(default_factory=list)  # 起こした気持ち(テスト・ログ用)

    def to_json(self) -> dict[str, Any]:
        return {"line": self.line, "face": self.face, "stage": self.stage, "spoke": self.spoke}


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
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
    ) -> None:
        """is_busy: 返事を生成中か(生成中はセリフを出さない)。clock は秒(テストで進める)。"""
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

        # 3) 声
        if result.line and self._speech:
            utter = self._speech.begin(session_id or "touch")
            if utter:
                utter.say(result.line, result.face or "neutral")
                utter.finish()
                result.spoke = True
        if result.line:
            self._last_line[cid] = result.line
        return result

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
