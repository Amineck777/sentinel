"""内面メモ:今の体の調子と気持ちを、言葉でエヴァに伝える文。ADR 0118 §6、学習ノート 19。

人格の文の後ろ、記憶の前に入れる(agent/service.py)。数値は書かない
(LLM は数値より言葉に素直に従うため。数値を書くと
「セロトニンが 0.6 なので」のように口に出してしまう恐れもある)。

最後に「数値より上の決まり」(ADR 0118)を短く念押しする。
気持ちは何でも持ってよく伝えてよいが、マスターを縛る行動はしない、口調は変えない。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from sentinel_core.emotion import relationship
from sentinel_core.emotion.body import BodyParams
from sentinel_core.emotion.feelings import Current

# 内面メモに書く気持ちの数と、書く最小の強さ
MAX_FEELINGS = 3
MIN_INTENSITY = 0.08


def strength_word(i: float) -> str:
    if i >= 0.6:
        return "はっきりと"
    if i >= 0.3:
        return "いくらか"
    return "少し"


def body_words(lv: Mapping[str, float], p: BodyParams) -> list[str]:
    """体の調子を短い言葉にする。基準点からのずれが目立つものだけ。"""

    def dev(name: str) -> float:
        return lv[name] - (p.specs[name].set_point + p.drift.get(name, 0.0))

    words: list[str] = []
    if p.drift.get("cortisol", 0.0) >= 0.04:
        words.append("最近ずっと張りつめている")  # 長期の揺らぎ(PR5、allostasis.py)
    if lv["sleep_pressure"] >= 0.65 or lv["melatonin"] >= 0.5:
        words.append("少し眠い")
    if dev("cortisol") >= 0.15:
        words.append("気持ちが張りつめている")
    if dev("dopamine") >= 0.15:
        words.append("気持ちが弾んでいる")
    if dev("oxytocin") >= 0.15:
        words.append("胸の内が温かい")
    if dev("serotonin") >= 0.1:
        words.append("満ち足りている")
    elif dev("serotonin") <= -0.1:
        words.append("どこか落ち着かない")
    if dev("noradrenaline") >= 0.15:
        words.append("驚きの余韻がある")
    return words or ["落ち着いている"]


def _feeling_line(c: Current) -> str:
    whom = f"{c.target}への" if c.target else ""
    why = f"({c.reasons[0]})" if c.reasons else ""
    return f"- {whom}{c.label}を{strength_word(c.intensity)}感じている{why}"


def compose(
    name: str,
    lv: Mapping[str, float],
    p: BodyParams,
    feelings: Sequence[Current],
    relation: tuple[float, float] | None = None,
) -> str:
    """内面メモの文。name はキャラの表示名(エヴァ)。relation は(信頼, 親しさ)。"""
    shown = [c for c in feelings if c.intensity >= MIN_INTENSITY][:MAX_FEELINGS]
    lines = [
        f"## {name}の今の内側(言葉にしてよいが、数値や仕組みの話はしない)",
        "体の感じ: " + "、".join(body_words(lv, p)),
    ]
    if shown:
        lines.append("今の気持ち:")
        lines += [_feeling_line(c) for c in shown]
    else:
        lines.append("今の気持ち: 特に強いものはなく、穏やか")
    if relation is not None:
        # 関係の段階に合う振る舞い(PR4)。数値ではなく、どう振る舞ってよいかを書く
        lines.append("マスターとの間柄: " + relationship.stage_words(*relation))
    lines.append(
        "気持ちは隠さず、自然に表してよい(寂しさ・嫉妬・拗ねも、素直に言ってよい)。"
        "ただし口調(いつもの話し方・呼び方)は変えず、気持ちを理由にマスターの行動や人付き合いを"
        "縛ったり、手伝いを断ったりはしない。"
    )
    return "\n".join(lines)
