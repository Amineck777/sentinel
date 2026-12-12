"""承認まわりのエヴァのセリフと、チャットの「はい」「やめて」の見分け(ADR 0123 PR2)。

セリフは LLM を通さない決まった文。キャラ Pack の character.yaml の lines: に書けば上書きできる。
- ask_approval: 許可を聞くとき。{summary} に道具の決まった文(「『a.txt』をゴミ箱へ移します」)が入る
- approval_declined: やめてと言われたとき
- approval_timeout: 待ち時間が過ぎたとき
- approval_button_only: 消す道具に文字の「はい」が来たとき(ボタンで押してもらう)
- tool_failed: 道具がうまくいかなかったとき。{summary} に理由が入る
- tool_not_done: 道具を使っていないのに「しました」と言ってしまったときに足す、言い直し
- timer_done: タイマーの時間が来たとき(PR5)。{summary} にタイマーの名前(「お茶」)が入る
- timer_done_plain: 名前の無いタイマーの時間が来たとき。{summary} に長さ(「3分」)が入る
"""

from __future__ import annotations

import re
import unicodedata

DEFAULT_LINES: dict[str, str] = {
    "ask_approval": "マスター、{summary}。よろしいでしょうか?",
    "approval_declined": "かしこまりました。やめておきます。",
    "approval_timeout": "お返事がありませんでしたので、やめておきました。",
    "approval_button_only": "こちらは念のため、ボタンで許可をお願いいたします。",
    "tool_failed": "申し訳ございません、うまくいきませんでした。{summary}",
    "tool_not_done": "……失礼いたしました、今のは言い間違いです。実際にはまだ何もしておりません。",
    "timer_done": "マスター、{summary}の時間になりました。",
    "timer_done_plain": "マスター、{summary}経ちました。お時間です。",
}


def approval_line(lines: dict[str, str] | None, key: str, summary: str = "") -> str:
    """Pack の lines(無ければ既定)から承認のセリフを作る。{summary} 以外の {} はそのまま残す。"""
    text = (lines or {}).get(key) or DEFAULT_LINES[key]
    return text.replace("{summary}", summary)


# 「はい」と見なす短い答え。文の一部ではなく、答えだけを打ったときに限る
# (「はい、でも別のファイルにして」のような条件つきは許可にしない)
_YES = {
    "はい", "はーい", "うん", "いいよ", "いいです", "お願い", "おねがい", "お願いします",
    "おねがいします", "どうぞ", "ok", "okay", "おk", "了解", "りょうかい", "やって", "よろしく",
    "許可", "許可します", "いいですよ", "ええ", "yes", "y",
}  # fmt: skip
# 「やめて」と見なす短い答え。やめるのは取り返しがつくので、どの道具でも文字で受け付ける
_NO = {
    "いいえ", "いや", "やめて", "やめる", "だめ", "ダメ", "やっぱりやめて", "キャンセル",
    "取り消し", "とりけし", "ストップ", "待って", "まって", "no", "n", "しないで", "やめ",
}  # fmt: skip
# 答えの前後に付きがちな飾り(句読点・記号・「、マスター」の呼びかけは無い想定)
_TRIM = re.compile(r"^[\s、。,.!！?？~〜ー…]+|[\s、。,.!！?？~〜…]+$")


def text_answer(content: str) -> bool | None:
    """チャットの文が承認への答えか。はい → True、やめて → False、答えでない → None。"""
    text = unicodedata.normalize("NFKC", content).strip().lower()
    text = _TRIM.sub("", text)
    if len(text) > 12:  # 長い文は答えではなく、ふつうの発言として扱う
        return None
    if text in _YES:
        return True
    if text in _NO or text in {w.lower() for w in _NO}:
        return False
    return None
