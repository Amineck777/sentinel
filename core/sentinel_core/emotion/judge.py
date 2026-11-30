"""会話の区切りの判定(ADR 0118 §4・§5・§7、学習ノート 19)。

記憶づくり(memory/extractor.py)の LLM 呼び出しに相乗りして、
「この会話で{キャラ}が何を・誰に・なぜ感じたか」と「関係(信頼・親しさ)がどう動いたか」を書かせる。
呼び出しの回数は増やさない(8GB の GPU で、もう1回 LLM を回す余裕はないため)。

ここは「計算だけ」:
- PROMPT: 記憶係への指示に足す文(キャラがいるときだけ足す)
- parse: LLM の出力の "affect" 欄を読む。壊れていたら None(記憶づくりは続ける)
- episode_pad: 出来事に付ける気持ちの形(PAD)と、重要度を上げるか
保存(気持ち・関係性の履歴)は engine/events.py の on_break。
出来事の列に書くのは memory/longterm/saving.py。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from sentinel_core.emotion.feelings import KINDS

# 出来事の重要度を上げる、気持ちの強さの下限と、上げる量
VIVID = 0.5
IMPORTANCE_BOOST = 0.1
# 1回で受け付ける気持ちの数と、自身の事実の数・長さ
MAX_EMOTIONS = 4
MAX_SELF_FACTS = 2
MAX_SELF_FACT_CHARS = 80
MASTER = "マスター"

# 記憶係への指示に足す文。{assistant} はキャラの表示名に置き換わる
PROMPT = (
    """
affect({assistant}の気持ちと、マスターとの関係。{assistant}の内側から見る):
出力の JSON に次の欄を足す。
"affect": {"emotions": [{"kind": "joy", "intensity": 0.6, "target": "マスター",
                         "reason": "試験に受かったと話してくれた"}],
           "relationship": {"trust": 0.0, "closeness": 0.02,
                            "reason": "趣味の話で打ち解けた", "milestone": null},
           "self_facts": [{"content": "{assistant}は星の話をするのが好き"}]}
- emotions は、この会話で{assistant}がはっきり感じた気持ちだけ(0〜4個。無ければ [])
  kind は次のどれか: """
    + ", ".join(f"{k}({v.label})" for k, v in KINDS.items())
    + """
  intensity は 0〜1。ふつうの雑談なら 0.3 以下
  target は気持ちが向かう相手。「マスター」か「すでに知っているもの」の名前。無ければ null
  reason は短い1文(何があってそう感じたか)
- 嫉妬・寂しさ・拗ねも、感じたなら書いてよい(気持ちとして持つことは自然なこと)
- relationship は、この会話で関係が動いたときだけ。動いていなければ 0
  trust(信頼: 任せてもらえた・正直に話してくれた・約束が守られた)、
  closeness(親しさ: 打ち解けた・個人的な話をしてくれた)。それぞれ −0.05〜0.05
  milestone は関係の節目になる出来事だけ(「初めて進路の相談をされた」など)。ふだんは null
- self_facts は、この会話の経験から{assistant}が自分について気づいたこと(好きなこと・関心・苦手)
  0〜2個。主語は「{assistant}は」。はっきり表れたときだけ(無ければ [])
  {assistant}の設定(名前・年齢・見た目・役割・話し方)や、マスターについてのことは書かない
"""
)


@dataclass(frozen=True)
class BreakEmotion:
    kind: str
    intensity: float
    target: str | None
    reason: str


@dataclass(frozen=True)
class BreakAffect:
    """区切りの判定1回分。"""

    emotions: list[BreakEmotion] = field(default_factory=list)
    trust: float = 0.0
    closeness: float = 0.0
    reason: str = ""
    milestone: str | None = None
    # キャラ自身について、経験から気づいたこと(PR5。facts に subject=self で入れる)
    self_facts: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        """気持ちと関係について、記録することが無いか(自身の事実は記憶の側で保存する)。"""
        return not self.emotions and not self.trust and not self.closeness and not self.milestone


_BY_LABEL = {v.label: k for k, v in KINDS.items()}


def _num(value: Any, lo: float, hi: float) -> float:
    try:
        x = float(value)
    except (TypeError, ValueError):
        return 0.0
    if x != x:  # NaN
        return 0.0
    return max(lo, min(hi, x))


def _text(value: Any, limit: int = 80) -> str:
    return str(value).strip()[:limit] if isinstance(value, str) else ""


def parse(data: Any, known_names: Iterable[str] = ()) -> BreakAffect | None:
    """出力の "affect" 欄を読む。使えない項目は捨て、全体が読めなければ None。

    target は「マスター」か既知の名前だけを残す(知らない名前は相手なしにする。
    LLM が作った名前を相手にすると、記憶に無い人物への嫉妬が生まれてしまうため)。
    """
    if not isinstance(data, dict):
        return None
    known = {MASTER, *known_names}
    emotions: list[BreakEmotion] = []
    raw = data.get("emotions")
    for x in raw if isinstance(raw, list) else []:
        if not isinstance(x, dict):
            continue
        kind = str(x.get("kind", "")).strip()
        kind = kind if kind in KINDS else _BY_LABEL.get(kind, "")
        intensity = _num(x.get("intensity"), 0.0, 1.0)
        if not kind or intensity <= 0:
            continue
        target = x.get("target")
        target = target.strip() if isinstance(target, str) and target.strip() in known else None
        emotions.append(BreakEmotion(kind, intensity, target, _text(x.get("reason"))))
    rel = data.get("relationship")
    rel = rel if isinstance(rel, dict) else {}
    milestone = _text(rel.get("milestone")) or None
    self_facts: list[str] = []
    raw_self = data.get("self_facts")
    for x in raw_self if isinstance(raw_self, list) else []:
        content = x.get("content") if isinstance(x, dict) else x
        if isinstance(content, str) and 0 < len(content.strip()) <= MAX_SELF_FACT_CHARS:
            self_facts.append(content.strip())
    return BreakAffect(
        emotions=emotions[:MAX_EMOTIONS],
        trust=_num(rel.get("trust"), -0.05, 0.05),
        closeness=_num(rel.get("closeness"), -0.05, 0.05),
        reason=_text(rel.get("reason")),
        milestone=milestone,
        self_facts=self_facts[:MAX_SELF_FACTS],
    )


def episode_pad(emotions: Sequence[BreakEmotion]) -> tuple[float, float, float] | None:
    """出来事に付ける気持ちの形(PAD)。強さで重みを付けた平均。気持ちが無ければ None。"""
    total = sum(e.intensity for e in emotions)
    if total <= 0:
        return None
    p = sum(KINDS[e.kind].pad[0] * e.intensity for e in emotions) / total
    a = sum(KINDS[e.kind].pad[1] * e.intensity for e in emotions) / total
    d = sum(KINDS[e.kind].pad[2] * e.intensity for e in emotions) / total
    return (round(p, 3), round(a, 3), round(d, 3))


def boosted_importance(importance: float, emotions: Sequence[BreakEmotion]) -> float:
    """強い気持ちが動いた出来事は、少し大事にする(よく思い出される)。"""
    if any(e.intensity > VIVID for e in emotions):
        return min(1.0, importance + IMPORTANCE_BOOST)
    return importance
