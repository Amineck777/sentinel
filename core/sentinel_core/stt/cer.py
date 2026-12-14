"""文字誤り率(CER)。聞き取りの正確さを比べる物差し(scripts/bench_stt.py で使う)。

CER = (正解から聞き取りへ直すのに要る 文字の置き換え+抜け+余分 の数) / 正解の文字数。
日本語は単語の区切りが無いので、単語ではなく文字で数える。0 が完璧、低いほど良い。
句読点・空白は数えない(エンジンごとに付け方が違い、意味は変わらないため)。
"""

from __future__ import annotations

import re
import unicodedata

_IGNORE = re.compile(r"[\s、。,.!?！？…・「」『』()（）]+")


def normalize(text: str) -> str:
    """比べる前にそろえる: 全角英数を半角に(NFKC)、英字を小文字に、句読点と空白を除く。"""
    return _IGNORE.sub("", unicodedata.normalize("NFKC", text).lower())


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
