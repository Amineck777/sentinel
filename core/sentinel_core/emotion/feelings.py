"""気持ち(1件ずつ)。ADR 0118 §3、学習ノート 19。

body.py と同じく「計算だけ」のモジュール(DB に触らない)。保存は engine.py。

1件の気持ち = 種類・強さ・向かう相手・理由・出どころ・作られた時刻。
- 強さは種類ごとの半減期で薄れ、0.05 を切ったら「もう無い」とみなす
- 同じ種類・同じ相手の気持ちが重なったら、読むときに 1 − Π(1 − 強さ) でまとめる
  (足し算だと何度も重なるうちに 1 を超えてしまうため。「どれか1つでも強ければ強い」)
- 気持ちが生まれるとき、体の層の「感じやすさ」(ホルモンの今の値)で強さが変わり、
  生まれた気持ちはホルモンを出す(分泌)。この往復が「有機的」の中心
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

from sentinel_core.emotion.body import BodyParams, decay

# これより弱くなった気持ちは「もう無い」とみなす
FADED = 0.05


@dataclass(frozen=True)
class Kind:
    """気持ちの種類の性質。

    pad:   この気持ちが表に出すときの形(快・覚醒・支配。−1〜1)
    half_life_min: 薄れる速さ
    gains: 感じやすくするホルモンと係数。正なら「そのホルモンが基準点より高いほど強く感じる」、
           負なら「低いほど強く感じる」(例: 悲しみはセロトニンが低いほど強い)
    secretes: 強さ 1 あたりに出すホルモンの量(負なら下げる)
    face:  アバターの表情の名前(expression.py の EMOTIONS)。PR3 で使う
    """

    label: str
    pad: tuple[float, float, float]
    half_life_min: float
    gains: Mapping[str, float] = field(default_factory=dict)
    secretes: Mapping[str, float] = field(default_factory=dict)
    face: str = "neutral"


# 種類の表(ADR 0118 §3)。数値は目安で、シミュレーターと turn_logs を見ながら調整する
KINDS: dict[str, Kind] = {
    "joy": Kind(
        "喜び",
        (0.6, 0.4, 0.2),
        15,
        gains={"dopamine": 1.5},
        secretes={"dopamine": 0.25, "oxytocin": 0.05},
        face="joy",
    ),
    "relief": Kind(
        "安心",
        (0.4, -0.3, 0.2),
        30,
        gains={"serotonin": 1.0},
        secretes={"serotonin": 0.08, "cortisol": -0.1},
        face="joy",
    ),
    "gratitude": Kind(
        "感謝",
        (0.5, 0.0, 0.0),
        30,
        gains={"oxytocin": 1.5},
        secretes={"oxytocin": 0.2},
        face="joy",
    ),
    "pride": Kind(
        "誇り",
        (0.5, 0.2, 0.5),
        30,
        gains={"dopamine": 1.0},
        secretes={"dopamine": 0.15},
        face="joy",
    ),
    "shy": Kind(
        "照れ",
        (0.3, 0.4, -0.3),
        10,
        gains={"oxytocin": 1.5},
        secretes={"noradrenaline": 0.1},
        face="fun",
    ),
    "curiosity": Kind(
        "好奇心",
        (0.3, 0.4, 0.1),
        20,
        gains={"dopamine": 1.5},
        secretes={"dopamine": 0.1},
        face="fun",
    ),
    "surprise": Kind(
        "驚き",
        (0.0, 0.7, 0.0),
        3,
        gains={"noradrenaline": 1.5},
        secretes={"noradrenaline": 0.3},
        face="surprised",
    ),
    "loneliness": Kind(
        "寂しさ",
        (-0.4, -0.2, -0.2),
        120,
        gains={"oxytocin": 1.5, "serotonin": -1.0},
        secretes={"cortisol": 0.05},
        face="sorrow",
    ),
    "sadness": Kind(
        "悲しみ",
        (-0.6, -0.3, -0.3),
        60,
        gains={"serotonin": -1.5, "cortisol": 1.0},
        secretes={"cortisol": 0.15, "serotonin": -0.05},
        face="sorrow",
    ),
    "worry": Kind(
        "心配",
        (-0.3, 0.4, -0.3),
        60,
        gains={"cortisol": 1.5},
        secretes={"cortisol": 0.12},
        face="sorrow",
    ),
    "irritation": Kind(
        "苛立ち",
        (-0.4, 0.5, 0.3),
        20,
        gains={"cortisol": 1.5, "sleep_pressure": 0.8, "serotonin": -1.5},
        secretes={"cortisol": 0.1},
        face="angry",
    ),
    "jealousy": Kind(
        "嫉妬",
        (-0.4, 0.4, -0.1),
        60,
        gains={"oxytocin": 2.0, "serotonin": -1.0},
        secretes={"cortisol": 0.08},
        face="angry",
    ),
    "sulk": Kind(
        "拗ね",
        (-0.3, -0.1, 0.1),
        30,
        gains={"oxytocin": 1.0},
        face="sorrow",
    ),
}


@dataclass(frozen=True)
class Feeling:
    """保存された気持ち1件。intensity は生まれたときの強さ(感じやすさを掛けたあと)。"""

    id: str
    kind: str
    intensity: float
    at: datetime
    half_life_min: float
    target: str | None = None  # 向かう相手の名前(「マスター」「佐藤さん」など)。無いこともある
    reason: str = ""
    source: str = ""  # rule:名前 / tag / manual / extract(PR4)


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def gain(kind: str, levels: Mapping[str, float], p: BodyParams) -> float:
    """体の今の調子による感じやすさ。Π(1 + 係数 × (値 − 基準点))、0.3〜2.0 に収める。

    睡眠圧には基準点が無いので、0.5 を基準にする(半分より疲れていれば感じやすい)。
    """
    g = 1.0
    for hormone, k in KINDS[kind].gains.items():
        base = p.specs[hormone].set_point + p.drift.get(hormone, 0.0) if hormone in p.specs else 0.5
        g *= 1 + k * (levels[hormone] - base)
    return _clamp(g, 0.3, 2.0)


def intensity_now(f: Feeling, now: datetime) -> float:
    return decay(f.intensity, f.half_life_min, (now - f.at).total_seconds() / 60)


@dataclass(frozen=True)
class Current:
    """今ある気持ち(同じ種類・同じ相手をまとめたもの)。"""

    kind: str
    target: str | None
    intensity: float
    reasons: tuple[str, ...]
    ids: tuple[str, ...]

    @property
    def label(self) -> str:
        return KINDS[self.kind].label


def current(feelings: Iterable[Feeling], now: datetime) -> list[Current]:
    """今ある気持ちを、強い順に。同じ種類・同じ相手は 1 − Π(1 − 強さ) でまとめる。"""
    groups: dict[tuple[str, str | None], list[tuple[float, Feeling]]] = {}
    for f in feelings:
        i = intensity_now(f, now)
        if i >= FADED and f.kind in KINDS:
            groups.setdefault((f.kind, f.target), []).append((i, f))
    out: list[Current] = []
    for (kind, target), items in groups.items():
        rest = 1.0
        for i, _ in items:
            rest *= 1 - min(i, 1.0)
        items.sort(key=lambda x: -x[0])  # 理由は強いものから
        out.append(
            Current(
                kind=kind,
                target=target,
                intensity=1 - rest,
                reasons=tuple(dict.fromkeys(f.reason for _, f in items if f.reason)),
                ids=tuple(f.id for _, f in items),
            )
        )
    out.sort(key=lambda c: -c.intensity)
    return out


def pad_summary(
    body_pad: tuple[float, float, float], now_feelings: Iterable[Current], weight: float = 0.6
) -> tuple[float, float, float]:
    """表情と声のための PAD 要約 = 体の PAD + Σ 気持ちの形 × 強さ × weight。"""
    p, a, d = body_pad
    for c in now_feelings:
        kp, ka, kd = KINDS[c.kind].pad
        p += kp * c.intensity * weight
        a += ka * c.intensity * weight
        d += kd * c.intensity * weight
    return (_clamp(p, -1, 1), _clamp(a, -1, 1), _clamp(d, -1, 1))


# 文ごとの表情の推測が「ふつう」のとき、一番強い気持ちの顔へ寄せる最小の強さ
BIAS_MIN = 0.3


def bias_face(now_feelings: Iterable[Current]) -> str | None:
    """一番強い気持ちが BIAS_MIN 以上なら、その表情の名前(expression.py の EMOTIONS)。"""
    top = next(iter(now_feelings), None)
    if top is None or top.intensity < BIAS_MIN:
        return None
    face = KINDS[top.kind].face
    return None if face == "neutral" else face


def idle_face(
    pad: tuple[float, float, float], now_feelings: Iterable[Current]
) -> tuple[str, float]:
    """待機中の顔(表情の名前, 強さ 0〜1)。強い気持ちがあればその顔、無ければ気分(PAD)から。

    強さは控えめ(最大 0.5)。待機中にずっと満面の笑み・泣き顔だと不自然なため。
    """
    feelings = list(now_feelings)
    face = bias_face(feelings)
    if face is not None:
        return face, min(0.5, feelings[0].intensity * 0.6)
    p = pad[0]
    if p >= 0.3:
        return "fun", min(0.5, (p - 0.2) * 1.5)  # 穏やかに機嫌がよい(VRM の relaxed)
    if p <= -0.15:
        return "sorrow", min(0.5, (-p - 0.1) * 1.5)
    return "neutral", 0.0
