"""言葉づくり(ADR 0124 PR3、設計書「言葉の作り方と届け方」)。

話すと決めたあとに1回だけ LLM(いまのキャラのモデル)に頼み、1〜2文・max_chars 字以内の声かけを作る。
compose_timeout_s 秒で返ってこない・口調の検査に落ちたら、決まったセリフ(lines.py)に替える。

LLM には「なぜ今話すのか」(きっかけと中身)と今の時刻、言ってはいけないこと(責める・急かす・長話)
だけを渡す。人格の文・今の気持ち・直近の会話は ChatService.quick_line が添える。
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from sentinel_core.proactive.lines import describe_minutes
from sentinel_core.proactive.triggers import Candidate

# (文, 表情の名前) を返す。間に合わなければ None。ChatService.quick_line と同じ形
QuickLine = Callable[[str, float], Awaitable[tuple[str, str] | None]]


@dataclass(frozen=True)
class Composed:
    line: str
    face: str
    source: str  # llm / fixed


def describe(cand: Candidate, quiet_start: str) -> str:
    """きっかけを、LLM に渡す「なぜ今話すのか」の1文にする。"""
    info = cand.info
    if cand.trigger == "day_start":
        text = "今日はじめてマスターが PC の前に来ました。朝の挨拶をしてください"
        note = info.get("reflection")
        if note:
            # 夜の振り返り(ADR 0129)。必ず触れさせると毎朝同じ形になるので「触れてもよい」にとどめる
            first = str(note).splitlines()[0][:80]
            text += (
                f"。昨夜あなたは「{first}」と振り返りました。自然なら一言だけ触れてもかまいません"
            )
        return text
    if cand.trigger == "day_end":
        return f"もうすぐ{quiet_start}で、マスターが休む時間です。まだ PC の前にいらっしゃいます"
    if cand.trigger == "welcome_back":
        away = describe_minutes(float(info.get("away_min", 30)))
        return f"マスターが{away}ほど席を外して、いま戻ってきました"
    if cand.trigger == "long_work":
        worked = describe_minutes(float(info.get("worked_min", 90)))
        return f"マスターが{worked}休まず作業を続けています。休憩をそっとすすめてください"
    return str(info.get("reason") or "マスターに話しかけたいことがあります")


def proactive_cue(cand: Candidate, now: datetime, quiet_start: str, max_chars: int) -> str:
    """quick_line に渡す合図(user の発言として渡すが、会話の履歴には残らない)。"""
    local = now.astimezone()
    return (
        "(これはマスターの発言ではありません。あなたから自分で話しかける場面です。"
        f"きっかけ: {describe(cand, quiet_start)}。今は{local.hour}時{local.minute:02d}分です。"
        f"マスターへ、1〜2文・{max_chars}字以内で、自然に声をかけてください。"
        "責めたり、急かしたり、長く話したりしないでください。"
        "この括弧の文そのものには触れないでください)"
    )


# 合図をそのまま繰り返してしまったときに出やすい言葉
_ECHO = ("きっかけ", "括弧", "話しかける場面")
_MARKDOWN = re.compile(r"\*\*|`|^#|^\s*[-*]\s|\n\s*[-*]\s")
_QUOTES = "「」『』\"'"


def check_line(text: str, max_chars: int) -> str | None:
    """LLM の声かけを確かめる(評価セットの口調の決まりと同じ考え方)。通らなければ None。

    - 空・長すぎる(max_chars 字を超える)
    - 「マスター」を2回以上呼ぶ(評価で一番多かった崩れ)
    - 太字や箇条書きなどの書式
    - 合図の文を繰り返している
    """
    line = " ".join(text.split()).strip(_QUOTES + " ")
    if not line or len(line) > max_chars:
        return None
    if line.count("マスター") > 1:
        return None
    if _MARKDOWN.search(text) or any(w in line for w in _ECHO):
        return None
    return line


async def compose(
    cand: Candidate,
    fixed: str,
    quick_line: QuickLine | None,
    *,
    now: datetime,
    quiet_start: str,
    max_chars: int,
    timeout: float,
) -> Composed:
    """声かけの言葉を作る。LLM が使えなければ決まったセリフ(fixed)のまま。"""
    if quick_line is None or timeout <= 0:
        return Composed(fixed, "neutral", "fixed")
    got = await quick_line(proactive_cue(cand, now, quiet_start, max_chars), timeout)
    if got is None:
        return Composed(fixed, "neutral", "fixed")
    line = check_line(got[0], max_chars)
    if line is None:
        return Composed(fixed, "neutral", "fixed")
    return Composed(line, got[1] or "neutral", "llm")
