"""長期の揺らぎ(アロスタシス)。ADR 0118 §2、学習ノート 19。

体の層の基準点(set point)は性格で決まっていて、ふだんは動かない。
けれど、何日もストレスが続くと「最近ずっと張りつめている」状態になり、
何もない時でもコルチゾールが少し高い(基準点そのものが上がる)。落ち着いた日が続けば、ゆっくり戻る。
これを「長期の揺らぎ」として、基準点に足すずれ(drift)で表す。

考え方:
- 直近24時間のコルチゾールの「基準点からの高さ」の平均(= その日のストレスの量)を見る
- 平均が FLOOR を超えた分 × GAIN を「目指す揺らぎ」とする(上限 MAX)
- 今の揺らぎは、目指す揺らぎへ半減期 HALF_LIFE_DAYS でゆっくり近づく
  (1日だけ大変だった、では動かない。何日も続くと効いてくる)

基準点からの高さは「揺らぎを含めた基準点」から測る。揺らぎ自体をストレスと数えると、
一度上がった揺らぎが自分を支えて戻らなくなるため。
ここも「計算だけ」(DB に触らない)。保存は engine.py。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sentinel_core.emotion import body
from sentinel_core.emotion.body import BodyParams, BodyState

# 揺らぎの上限(コルチゾールの基準点に足す最大)
MAX = 0.1
# 1日のストレスの平均が、これを超えた分だけ効く(朝のコルチゾールの山など、ふだんの分を除く)
FLOOR = 0.02
GAIN = 1.5
# 目指す揺らぎへ近づく速さ(半減期、日)
HALF_LIFE_DAYS = 7.0
# 見直す間隔(時間)。毎ターン計算するほどのものではない
UPDATE_EVERY_HOURS = 6.0
# 平均をとる区間と、見る点の数(1時間ごと)
WINDOW_HOURS = 24


def daily_stress(state: BodyState, now: datetime, p: BodyParams) -> float:
    """直近24時間のコルチゾールの、基準点(揺らぎ込み)からの高さの平均。"""
    base = p.specs["cortisol"].set_point + p.drift.get("cortisol", 0.0)
    total = 0.0
    for h in range(WINDOW_HOURS):
        lv = body.levels(state, now - timedelta(hours=h), p)
        total += lv["cortisol"] - base
    return total / WINDOW_HOURS


def target(stress: float) -> float:
    return max(0.0, min(MAX, (stress - FLOOR) * GAIN))


def step(current: float, goal: float, elapsed_days: float) -> float:
    """今の揺らぎを、目指す揺らぎへ elapsed_days 分だけ近づける。"""
    if elapsed_days <= 0:
        return current
    keep = 0.5 ** (elapsed_days / HALF_LIFE_DAYS)
    return float(goal + (current - goal) * keep)
