"""脳波モード(ADR 0118 §2、学習ノート 19)。

体の層(ホルモン)と「今していること」(話しているか・どれだけ黙っているか)から、
全体の状態を5つの帯の割合(合計 1)で要約する。脳波を測るのではなく、状態に付けた名前。

| 帯 | 状態 | 主に強くなる条件 | 使い道 |
|---|---|---|---|
| delta δ | 眠り | 夜に長く無操作・眠気が高い | アバター「おやすみ」・記憶の整理 |
| theta θ | まどろみ | 待機が続き、眠気が中くらい | アバター「うとうと」・ささやき・ゆっくり |
| alpha α | くつろぎ | 待機中、張りつめていない | アバター「待機」 |
| beta β | 会話・集中 | 話している最中 | 聞く・話す |
| gamma γ | 高揚 | ドーパミンとノルアドレナリンが急に高い | アバター「高揚」・話すのを少し速く |

body.py と同じく「計算だけ」(DB に触らない)。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from sentinel_core.emotion.body import BodyParams, in_night

BANDS = ("delta", "theta", "alpha", "beta", "gamma")
LABELS = {
    "delta": "δ 眠り",
    "theta": "θ まどろみ",
    "alpha": "α くつろぎ",
    "beta": "β 会話・集中",
    "gamma": "γ 高揚",
}

# 話し終えてから「会話中」の感じが半分に薄れるまでの分数
TALK_HALF_MIN = 5.0
# 話す速さを変える幅(±5%)
SPEED_RANGE = 0.05


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _dev(lv: Mapping[str, float], p: BodyParams, name: str) -> float:
    """基準点からのずれ(気持ちや出来事で動いた分)。"""
    return lv[name] - (p.specs[name].set_point + p.drift.get(name, 0.0))


@dataclass(frozen=True)
class Waves:
    """5つの帯の割合と、そこから決まるもの。"""

    bands: dict[str, float]
    dominant: str
    # 話す速さに掛ける倍率(0.95〜1.05)
    speed: float

    def to_json(self) -> dict[str, object]:
        return {
            "bands": {k: round(v, 3) for k, v in self.bands.items()},
            "dominant": self.dominant,
            "label": LABELS[self.dominant],
            "speed": round(self.speed, 3),
        }


def compute(
    lv: Mapping[str, float],
    p: BodyParams,
    now: datetime,
    idle_min: float | None,
) -> Waves:
    """5つの帯を計算する。idle_min はマスターが最後に話しかけてからの分数(初めてなら None)。

    考え方:
    - 「会話中らしさ」talk は、話した直後が 1 で、5分ごとに半分になる
    - 「眠気」sleepy は、睡眠圧とメラトニンから
    - 黙っている(rest = 1 − talk)ほど、眠気に応じて δ・θ・α に分かれる
    - γ だけは会話中でも待機中でも、ドーパミンとノルアドレナリンの急な上がりで出る
    """
    talk = 0.0 if idle_min is None else 0.5 ** (max(0.0, idle_min) / TALK_HALF_MIN)
    rest = 1.0 - talk
    sleepy = _clamp(0.6 * lv["sleep_pressure"] + 0.8 * lv["melatonin"])
    # 夜に sleep_gap_minutes 以上黙っていれば「眠っている」(睡眠圧の計算と同じ条件)
    asleep = idle_min is None or (idle_min >= p.sleep_gap_min and in_night(now, p))
    tense = _clamp(2 * max(0.0, _dev(lv, p, "cortisol")))
    spark = _clamp(2.5 * (max(0.0, _dev(lv, p, "dopamine")) + _dev(lv, p, "noradrenaline")) - 0.1)

    raw = {
        "delta": rest * sleepy * (1.0 if asleep else 0.15),
        "theta": rest * sleepy * (0.3 if asleep else 0.8),
        "alpha": rest * (1 - sleepy) * (1 - 0.6 * tense),
        "beta": 0.8 * talk + 0.3 * rest * tense,  # 高揚(γ)が会話中でも勝てるよう 0.8
        "gamma": spark * (0.5 + 0.5 * talk),
    }
    total = sum(raw.values())
    if total <= 0:
        bands = dict.fromkeys(BANDS, 0.0) | {"alpha": 1.0}
    else:
        bands = {k: raw[k] / total for k in BANDS}
    dominant = max(BANDS, key=lambda k: bands[k])
    # まどろみ・眠りはゆっくり、高揚は少し速く(±5% に収める)
    shift = bands["gamma"] - bands["theta"] - 0.5 * bands["delta"]
    speed = 1.0 + SPEED_RANGE * math.tanh(2 * shift)
    return Waves(bands=bands, dominant=dominant, speed=speed)
