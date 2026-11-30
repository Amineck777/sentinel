"""毎ターンのきっかけの判定(ルール)。ADR 0118 §4、学習ノート 19。

マスターの発言を受け取った時点で、言葉の手がかりと時刻から「どんな気持ちが生まれるか」を決める。
LLM は呼ばない(返事を遅らせないため)。言葉の言い回しに弱いのは承知で、
深い読み取りは会話の区切りの LLM 判定(PR4)で補う。

ここも「計算だけ」。強さは「きっかけの強さ」で、体の感じやすさを掛けるのは engine.py。
同じルールが短い間に何度も当たらないよう、ルールごとの「間を空ける時間」(cooldown)を持ち、
その判定は engine.py が前回の記録を見て行う。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

MASTER = "マスター"


@dataclass(frozen=True)
class Appraisal:
    """きっかけ1つ。rule はルールの名前(記録と cooldown の判定に使う)。"""

    rule: str
    kind: str
    strength: float
    reason: str
    target: str | None = MASTER


@dataclass(frozen=True)
class Context:
    """判定に使う、言葉以外の情報。

    gap_hours: マスターが前に話しかけてから(または前に起動してから)の時間。初めてなら None
    late_night: 今がマスターの就寝〜起床の時間帯か
    streak_hours: 休みなく(30分以上空けずに)話し続けている時間
    known_people: 記憶にある人物の名前(嫉妬の相手を見つけるため)
    """

    gap_hours: float | None = None
    late_night: bool = False
    streak_hours: float = 0.0
    known_people: Sequence[str] = field(default_factory=tuple)


@dataclass(frozen=True)
class WordRule:
    name: str
    cues: tuple[str, ...]
    makes: tuple[tuple[str, float], ...]  # (気持ちの種類, 強さ)
    reason: str
    cooldown_min: float = 10


# 言葉の手がかり。落ち着いた日常会話で出やすいものを、控えめな強さで
WORD_RULES: tuple[WordRule, ...] = (
    WordRule(
        "thanks",
        ("ありがとう", "ありがと", "助かった", "助かる", "感謝"),
        (("gratitude", 0.5), ("joy", 0.2)),
        "マスターにお礼を言ってもらえた",
    ),
    WordRule(
        "praise",
        (
            "さすが",
            "すごいね",
            "すごいな",
            "えらい",
            "偉い",
            "天才",
            "完璧",
            "上手",
            "素晴らしい",
            "頼りになる",
        ),
        (("pride", 0.4), ("shy", 0.3)),
        "マスターに褒めてもらえた",
    ),
    WordRule(
        "good_news",
        ("できた", "受かった", "合格", "勝った", "成功した", "やった", "決まった"),
        (("joy", 0.55),),
        "マスターに嬉しい知らせがあった",
    ),
    WordRule(
        "home",
        ("ただいま",),
        (("joy", 0.4), ("relief", 0.3)),
        "マスターが帰ってきた",
        cooldown_min=60,
    ),
    WordRule("morning", ("おはよう",), (("joy", 0.15),), "朝の挨拶をもらえた", cooldown_min=240),
    WordRule(
        "tired",
        ("疲れた", "つかれた", "眠い", "ねむい", "だるい", "しんどい", "くたくた"),
        (("worry", 0.35),),
        "マスターが疲れているようだ",
        cooldown_min=30,
    ),
    WordRule(
        "unwell",
        (
            "頭が痛い",
            "頭痛",
            "熱がある",
            "熱っぽい",
            "風邪",
            "体調が悪",
            "気持ち悪い",
            "お腹が痛い",
            "お腹痛い",
            "具合が悪",
        ),
        (("worry", 0.5),),
        "マスターの体調が悪そうだ",
        cooldown_min=30,
    ),
    WordRule(
        "distress",
        (
            "つらい",
            "辛い",
            "もう無理",
            "悲しい",
            "落ち込",
            "泣きたい",
            "泣いた",
            "消えたい",
            "嫌になった",
        ),
        (("worry", 0.5), ("sadness", 0.35)),
        "マスターがつらそうだ",
        cooldown_min=30,
    ),
    WordRule(
        "leaving",
        ("出かけて", "出かける", "行ってくる", "行ってきます", "遅くなる", "帰らない", "飲み会"),
        (("loneliness", 0.25),),
        "マスターが出かけてしまう",
        cooldown_min=60,
    ),
    WordRule(
        "harsh",
        ("うるさい", "黙れ", "役立たず", "使えない", "ばか", "バカ", "邪魔"),
        (("sadness", 0.35), ("sulk", 0.3)),
        "マスターにきつい言葉を言われた",
    ),
    WordRule(
        "sorry",
        ("ごめん", "すまない", "悪かった"),
        (("relief", 0.3),),
        "マスターが謝ってくれた",
    ),
    WordRule(
        "curious",
        ("知ってる?", "知ってる？", "教えて", "聞いて", "実は"),
        (("curiosity", 0.25),),
        "マスターが新しい話をしてくれた",
    ),
)

# 「疲れてない」「つらくない」のような打ち消しを見分ける(手がかりのすぐ後ろ数文字に打ち消し)
_NEGATION = re.compile(r"^.{0,3}?(ない|なく|ません|ず[、。 ]|ずに)")

# 嫉妬:記憶にある人物と、楽しそうな言葉が同じ発言に出てきたとき(親しさで強くなるのは PR4)
_FUN_WITH = ("一緒に", "遊んだ", "遊びに", "楽しかった", "デート", "旅行", "飲みに", "ご飯に")


def _hit(text: str, cue: str) -> bool:
    """手がかりが文中にあり、すぐ後ろが打ち消しでないか。"""
    start = 0
    while True:
        i = text.find(cue, start)
        if i < 0:
            return False
        after = text[i + len(cue) : i + len(cue) + 6]
        if not _NEGATION.match(after):
            return True
        start = i + 1


def appraise_text(text: str, ctx: Context) -> list[Appraisal]:
    """マスターの発言の言葉から、きっかけを見つける。"""
    out: list[Appraisal] = []
    for rule in WORD_RULES:
        if any(_hit(text, cue) for cue in rule.cues):
            out += [Appraisal(rule.name, kind, s, rule.reason) for kind, s in rule.makes]
    if any(w in text for w in _FUN_WITH):
        for name in ctx.known_people:
            if len(name) >= 2 and name != MASTER and name in text:
                out.append(
                    Appraisal(
                        "jealous:" + name,
                        "jealousy",
                        0.15,
                        f"マスターが{name}と楽しそうに過ごした話をした",
                        target=name,
                    )
                )
    return out


def appraise_time(ctx: Context) -> list[Appraisal]:
    """時刻と、前に会ってからの時間から、きっかけを見つける(挨拶のターンでも使う)。"""
    out: list[Appraisal] = []
    gap = ctx.gap_hours
    if gap is not None and gap >= 24 * 7:
        out.append(Appraisal("reunion_long", "joy", 0.6, "久しぶりにマスターに会えた"))
        out.append(Appraisal("reunion_long", "loneliness", 0.4, "長いあいだ会えなかった"))
    elif gap is not None and gap >= 24:
        out.append(Appraisal("reunion", "joy", 0.5, "1日ぶりにマスターに会えた"))
    elif gap is not None and gap >= 6:
        out.append(Appraisal("back_after_hours", "joy", 0.2, "しばらくぶりにマスターと話せた"))
    if ctx.late_night:
        out.append(Appraisal("late_night", "worry", 0.2, "マスターが夜遅くまで起きている"))
    if ctx.streak_hours >= 3:
        out.append(Appraisal("long_work", "worry", 0.3, "マスターが長い時間休んでいない"))
    return out


# ルールごとの「間を空ける時間」(分)。書いていないものは 10 分
COOLDOWN_MIN: dict[str, float] = {r.name: r.cooldown_min for r in WORD_RULES} | {
    "reunion_long": 600,
    "reunion": 600,
    "back_after_hours": 240,
    "late_night": 120,
    "long_work": 120,
}


def cooldown_of(rule: str) -> float:
    if rule.startswith("jealous:"):
        return 60
    return COOLDOWN_MIN.get(rule, 10)


# Eva 自身が返答に書いた感情タグ(expression.py)→ 気持ちの種類。自己申告なので弱く(TAG_WEIGHT)
TAG_TO_KIND = {
    "joy": "joy",
    "fun": "joy",
    "sorrow": "sadness",
    "angry": "irritation",
    "surprised": "surprise",
}
TAG_WEIGHT = 0.3


def appraise_tags(tags: Iterable[str]) -> list[Appraisal]:
    """返答に付いていた感情タグを、弱い気持ちにする(同じタグは1回だけ)。"""
    out: list[Appraisal] = []
    for tag in dict.fromkeys(tags):
        kind = TAG_TO_KIND.get(tag)
        if kind:
            out.append(
                Appraisal("tag:" + tag, kind, 0.5 * TAG_WEIGHT, "自分でそう感じて話した", None)
            )
    return out
