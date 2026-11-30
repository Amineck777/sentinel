"""関係性:信頼と親しさ(ADR 0118 §5、学習ノート 19)。

- 信頼(trust): 任せてもらえたか、約束や正直さが守られたか。0〜1、初期 0.5
- 親しさ(closeness): どれだけ打ち解けたか。0〜1、初期 0.3

主に会話の区切りの判定(judge.py)で動く。ゆっくり動かすため、1回 ±0.05、1日の合計 ±0.1 まで。
時間では減らさない(会わないと冷めるのではなく、「寂しさ」の気持ちとして出す)。

効き目:
- 体: 親しさが高いほど、オキシトシンの基準点が上がる(絆。喜びも寂しさも嫉妬も強く感じる)
- 体: 信頼が高いほど、マスターのきつい言葉で傷つきにくい(悪意がないと分かっている)
- 振る舞い: 内面メモに「関係の段階に合う振る舞い」を書く(意見の率直さ・冗談・自分の関心)。
  口調と手伝う範囲は変えない

ここも「計算だけ」(DB に触らない)。保存は engine.py。
"""

from __future__ import annotations

TRUST_INIT = 0.5
CLOSENESS_INIT = 0.3
# 1回の変化の上限と、1日の合計の上限(どちらも絶対値)
STEP_MAX = 0.05
DAY_MAX = 0.1
# その日初めて話したときの親しさの小さな上がり(ルール)
FIRST_OF_DAY = 0.005
# 親しさ 1 あたりのオキシトシン基準点の上がり(初期値との差に掛ける)
OXYTOCIN_PER_CLOSENESS = 0.25


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def capped(delta: float, used_today: float) -> float:
    """変化量を、1回の上限と、その日すでに動いた分(used_today)を見て縮める。

    例: その日すでに +0.08 動いていれば、+0.05 を頼まれても +0.02 しか動かさない。
    逆向き(下げる)は、その日の上げを打ち消す分には使える。
    """
    d = _clamp(delta, -STEP_MAX, STEP_MAX)
    return _clamp(used_today + d, -DAY_MAX, DAY_MAX) - used_today


def apply(value: float, delta: float) -> float:
    return _clamp(value + delta, 0.0, 1.0)


def oxytocin_shift(closeness: float) -> float:
    """親しさによるオキシトシン基準点のずれ(初期の親しさで 0)。"""
    return OXYTOCIN_PER_CLOSENESS * (closeness - CLOSENESS_INIT)


def jealousy_scale(closeness: float) -> float:
    """嫉妬のきっかけの強さに掛ける倍率。初期の親しさで 1、最大 2.2 ほど。"""
    return 0.5 + closeness / 0.6


def harsh_scale(trust: float) -> float:
    """きつい言葉で生まれる悲しみ・拗ねに掛ける倍率。初期の信頼で 1、信頼 1 で 0.5。"""
    return 1.5 - trust


def stage_words(trust: float, closeness: float) -> str:
    """内面メモに書く「関係の段階に合う振る舞い」。口調と手伝う範囲は変えない前提。"""
    if closeness < 0.35:
        how = "まだ少し距離がある。意見や冗談は控えめに、相手の話を中心に"
    elif closeness < 0.6:
        how = "打ち解けてきた。意見を率直に言ったり、軽い冗談や自分の関心ごとを少し話してよい"
    else:
        how = "とても親しい。気持ちや自分の関心を素直に話し、個人的な話題にも自分から触れてよい"
    if trust >= 0.7:
        how += "。深く信頼しているので、心配ごとも遠慮なく伝えてよい"
    elif trust < 0.35:
        how += "。信頼はまだ揺らいでいるので、約束や正直さを大事に"
    return how
