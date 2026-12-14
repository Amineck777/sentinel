"""声かけの決まったセリフ(ADR 0124)。

PR1 は決まったセリフだけで話す。PR3 で LLM の言葉づくりを足し、間に合わないときや口調が崩れたときに
ここへ戻る。キャラ Pack の character.yaml の lines: に同じ鍵で書けば上書きできる
(エヴァ用は persona_private の Pack に書く)。{summary} には、きっかけごとの中身が入る。
"""

from __future__ import annotations

DEFAULT_LINES: dict[str, str] = {
    "proactive_day_start": "おはようございます、マスター。今日もよろしくお願いいたします。",
    "proactive_day_end": "夜も更けてまいりました。そろそろお休みになりませんか。",
    "proactive_welcome_back": "おかえりなさいませ、マスター。",
    "proactive_welcome_back_long": "おかえりなさいませ。{summary}ぶりですね。",
    "proactive_long_work": "{summary}続けてお仕事ですね。少し目を休めませんか。",
    "proactive_plan": "マスター、{summary}のご予定、お忘れなく。",
    "proactive_follow_up": "マスター、昨日のご予定は、いかがでしたか。",
    "proactive_feeling": "少しだけ、お話ししてもよろしいでしょうか。",
    "proactive_reminder": "マスター、{summary}のお時間です。",
    # コアを閉じていた間に時刻が過ぎたリマインダー(次に起動したときに知らせる)
    "proactive_reminder_late": (
        "マスター、{summary}のお時間を過ぎておりました。お知らせが遅れて申し訳ございません。"
    ),
}


def proactive_line(lines: dict[str, str] | None, key: str, summary: str = "") -> str:
    """Pack の lines(無ければ既定)から声かけのセリフを作る。"""
    text = (lines or {}).get(key) or DEFAULT_LINES[key]
    return text.replace("{summary}", summary)


def describe_minutes(minutes: float) -> str:
    """「95分」→「1時間半」のような、セリフに入れる長さの言い方。"""
    m = int(round(minutes))
    if m < 60:
        return f"{m}分"
    hours, rest = divmod(m, 60)
    if rest < 15:
        return f"{hours}時間"
    if rest < 45:
        return f"{hours}時間半"
    return f"{hours + 1}時間"
