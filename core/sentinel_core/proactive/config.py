"""声かけの調整値と、歯車で変える設定(ADR 0124)。

- ProactiveConfig: config.yaml の proactive:(MAINTENANCE.md「声かけ」に意味を書く。ふだんは触らない)
- ProactiveSettings: 歯車 → 声かけ で変える値。DB の kv に保存する(検索・道具の設定と同じ置き方)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class ProactiveConfig:
    tick_seconds: float = 30  # 見回りの間隔
    after_chat_quiet_min: float = 10  # 会話のあと黙る分数
    away_min: float = 5  # 操作がこれだけ無ければ「席を外している」
    welcome_back_min: float = 30  # これ以上離れていたら「おかえり」
    long_work_min: float = 90  # これだけ続けて作業したら休憩の声かけ
    day_end_lead_min: float = 30  # 静かな時間帯に入るこの分数前から「おやすみ」の声かけ
    ignore_wait_min: float = 5  # 返事がなければ「無視」とする分数
    backoff_max: float = 4  # 無視が続いたとき、間隔を何倍まで延ばすか
    compose_timeout_s: float = 15  # 言葉づくりを待つ秒数(PR3)。過ぎたら決まったセリフ
    max_chars: int = 80  # 声かけ1回の長さの上限(PR3)
    presence_stale_min: float = 3  # シェルからの様子がこれだけ届かなければ「分からない」とみなす

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ProactiveConfig:
        # 知らない鍵は無視し、型だけそろえる(書き間違いで起動を止めない)
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        base = cls()
        return cls(**{k: type(getattr(base, k))(v) for k, v in known.items()})


@dataclass(frozen=True)
class Volume:
    """量の段階。min_interval_min=最短の間隔、daily_max=1日の上限、feeling_max=気持ちのきっかけの上限。"""

    min_interval_min: float
    daily_max: int
    feeling_max: int


# 量の段階(設計書「回数と間隔」)。リマインダーはどの段階でも鳴る
VOLUMES: dict[str, Volume] = {
    "low": Volume(120, 3, 0),
    "normal": Volume(60, 6, 1),
    "high": Volume(30, 12, 2),
    "off": Volume(0, 0, 0),
}

# きっかけの種類(歯車でオンオフする単位)。day は「一日のはじめ・終わり」の2つをまとめたもの
TRIGGER_KINDS = ("reminder", "plan", "welcome_back", "day", "long_work", "follow_up", "feeling")

_HHMM = re.compile(r"^([01]?\d|2[0-4]):([0-5]\d)$")


def parse_hhmm(text: str) -> int:
    """「8:00」「08:00」「24:00」を、0時からの分数にする。書き間違いは ValueError。"""
    m = _HHMM.match(text.strip())
    if not m:
        raise ValueError(f"時刻は HH:MM で書いてください: {text!r}")
    minutes = int(m.group(1)) * 60 + int(m.group(2))
    if minutes > 24 * 60:
        raise ValueError(f"時刻は 24:00 までです: {text!r}")
    return minutes % (24 * 60)


class KV(Protocol):
    def get_state(self, key: str) -> str | None: ...

    def set_state(self, key: str, value: str) -> None: ...


# 歯車で変える設定の初期値(設計書「設定と調整値」。2026-12-13 静かな時間帯は 0:00〜8:00 に決定)
SETTING_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "volume": "normal",
    "quiet_start": "00:00",
    "quiet_end": "08:00",
    "fullscreen_quiet": True,
    "snooze_minutes": 120,
    "triggers": {k: True for k in TRIGGER_KINDS},
}
_PREFIX = "proactive."


class ProactiveSettings:
    """歯車 → 声かけ の値。kv に「proactive.<名前>」で1つずつ保存する。"""

    def __init__(self, kv: KV) -> None:
        self._kv = kv

    def _get(self, name: str) -> str | None:
        return self._kv.get_state(_PREFIX + name)

    def enabled(self) -> bool:
        return self._get("enabled") != "0"

    def volume(self) -> Volume:
        return VOLUMES[self.volume_name()]

    def volume_name(self) -> str:
        v = self._get("volume") or SETTING_DEFAULTS["volume"]
        return v if v in VOLUMES else "normal"

    def quiet_hours(self) -> tuple[int, int]:
        """静かな時間帯を (始まり, 終わり) の 0時からの分数で。読めなければ初期値。"""
        try:
            start = parse_hhmm(self._get("quiet_start") or SETTING_DEFAULTS["quiet_start"])
            end = parse_hhmm(self._get("quiet_end") or SETTING_DEFAULTS["quiet_end"])
        except ValueError:
            start = parse_hhmm(SETTING_DEFAULTS["quiet_start"])
            end = parse_hhmm(SETTING_DEFAULTS["quiet_end"])
        return start, end

    def fullscreen_quiet(self) -> bool:
        return self._get("fullscreen_quiet") != "0"

    def snooze_minutes(self) -> float:
        try:
            return max(
                1.0, float(self._get("snooze_minutes") or SETTING_DEFAULTS["snooze_minutes"])
            )
        except ValueError:
            return float(SETTING_DEFAULTS["snooze_minutes"])

    def trigger_on(self, kind: str) -> bool:
        return self._get(f"trigger.{kind}") != "0"

    def to_json(self) -> dict[str, Any]:
        start, end = self.quiet_hours()
        return {
            "enabled": self.enabled(),
            "volume": self.volume_name(),
            "quiet_start": f"{start // 60:02d}:{start % 60:02d}",
            "quiet_end": f"{end // 60:02d}:{end % 60:02d}",
            "fullscreen_quiet": self.fullscreen_quiet(),
            "snooze_minutes": self.snooze_minutes(),
            "triggers": {k: self.trigger_on(k) for k in TRIGGER_KINDS},
        }

    def update(self, patch: dict[str, Any]) -> None:
        """画面から来た変更を確かめて保存する。おかしな値は ValueError(何も保存しない)。"""
        writes: dict[str, str] = {}
        for name, value in patch.items():
            if name in ("enabled", "fullscreen_quiet"):
                writes[name] = "1" if bool(value) else "0"
            elif name == "volume":
                if value not in VOLUMES:
                    raise ValueError(f"volume は {' / '.join(VOLUMES)} のどれか: {value!r}")
                writes[name] = str(value)
            elif name in ("quiet_start", "quiet_end"):
                parse_hhmm(str(value))  # 書き間違いならここで ValueError
                writes[name] = str(value).strip()
            elif name == "snooze_minutes":
                minutes = float(value)
                if not 1 <= minutes <= 24 * 60:
                    raise ValueError("snooze_minutes は 1〜1440 分です")
                writes[name] = str(minutes)
            elif name == "triggers":
                if not isinstance(value, dict):
                    raise ValueError("triggers は {種類: true/false} の形です")
                for kind, on in value.items():
                    if kind not in TRIGGER_KINDS:
                        raise ValueError(f"知らないきっかけです: {kind!r}")
                    writes[f"trigger.{kind}"] = "1" if bool(on) else "0"
            else:
                raise ValueError(f"知らない設定です: {name!r}")
        for name, text in writes.items():
            self._kv.set_state(_PREFIX + name, text)
