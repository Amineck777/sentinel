"""文字誤り率(CER)。聞き取りの正確さを比べる物差し(scripts/bench_stt.py で使う)。

CER = (正解から聞き取りへ直すのに要る 文字の置き換え+抜け+余分 の数) / 正解の文字数。
日本語は単語の区切りが無いので、単語ではなく文字で数える。0 が完璧、低いほど良い。
句読点・空白は数えない(エンジンごとに付け方が違い、意味は変わらないため)。
漢数字は算用数字にそろえてから比べる(「十五分」と「15分」は同じ意味なので誤りにしない。
2026-12-15 の実機計測で、数字の書き方の違いだけで CER が大きく見えた)。
"""

from __future__ import annotations

import re
import unicodedata

_IGNORE = re.compile(r"[\s、。,.!?！？…・「」『』()（）]+")


_DIGITS = {
    "〇": 0,
    "零": 0,
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_UNITS = {"十": 10, "百": 100, "千": 1000}
_KANJI_NUM = re.compile(r"[〇零一二三四五六七八九十百千万]+")


def _kanji_number(word: str) -> str:
    """漢数字のかたまり1つを算用数字にする(「二十四」→「24」、「三千五百」→「3500」)。

    「一二三」のように位の字が無い並びは、1字ずつ数字にする(「123」)。
    """
    if not any(c in _UNITS or c == "万" for c in word):
        return "".join(str(_DIGITS[c]) for c in word)
    total = 0  # 万より上の分
    section = 0  # 万未満の分
    digit = 0
    for c in word:
        if c in _DIGITS:
            digit = _DIGITS[c]
        elif c in _UNITS:
            section += (digit or 1) * _UNITS[c]  # 「十」だけなら 10(一十と書かないため)
            digit = 0
        elif c == "万":
            total += (section + digit or 1) * 10000
            section = digit = 0
    return str(total + section + digit)


def kanji_to_digits(text: str) -> str:
    """文の中の漢数字を算用数字にする。言葉の一部(「一緒」など)も変わるが、
    正解と聞き取りの両方に同じ変換をかけるので比べるのには困らない。"""
    return _KANJI_NUM.sub(lambda m: _kanji_number(m.group()), text)


def normalize(text: str) -> str:
    """比べる前にそろえる: 全角英数を半角に(NFKC)、英字を小文字に、漢数字を算用数字に、
    句読点と空白を除く。"""
    return _IGNORE.sub("", kanji_to_digits(unicodedata.normalize("NFKC", text).lower()))


def edit_distance(a: str, b: str) -> int:
    """レーベンシュタイン距離(1文字の置き換え・抜け・余分をそれぞれ1と数える)。"""
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(reference: str, hypothesis: str) -> float:
    """1文の CER。正解が空なら、聞き取りも空なら 0、何か出たら 1。"""
    ref, hyp = normalize(reference), normalize(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return edit_distance(ref, hyp) / len(ref)


def total_cer(pairs: list[tuple[str, str]]) -> float:
    """複数の文をまとめた CER(誤りの合計 ÷ 正解の文字数の合計。短い文に引っぱられない)。"""
    errors = 0
    chars = 0
    for ref, hyp in pairs:
        r, h = normalize(ref), normalize(hyp)
        errors += edit_distance(r, h)
        chars += len(r)
    return errors / chars if chars else 0.0
