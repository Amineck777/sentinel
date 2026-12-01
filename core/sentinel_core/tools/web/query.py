"""検索語の後始末(ADR 0119 のプライバシー)。外へ出る前に必ず通す。

検索語は LLM が会話から作るので、マスターの連絡先などが紛れ込むことがある。
形で見分けられるもの(メールアドレス・電話番号・郵便番号)は機械的に消す。
"""

from __future__ import annotations

import re
import unicodedata

MAX_QUERY_CHARS = 200

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
# 電話番号らしきもの(0 で始まる 10〜11 桁。ハイフン・空白・括弧の区切りを許す)
_PHONE = re.compile(r"(?<!\d)0\d{1,4}[-\s()]*\d{1,4}[-\s()]*\d{3,4}(?!\d)")
# 郵便番号らしきもの(〒123-4567 / 123-4567)
_POSTAL = re.compile(r"〒?\s*(?<!\d)\d{3}-\d{4}(?!\d)")


def scrub_query(query: str) -> str:
    """検索語から個人の連絡先の形の文字列を消し、空白を詰め、長さを切る。"""
    q = unicodedata.normalize("NFKC", query)
    q = "".join(ch for ch in q if unicodedata.category(ch) not in ("Cc", "Cf"))
    for pattern in (_EMAIL, _PHONE, _POSTAL):
        q = pattern.sub(" ", q)
    q = re.sub(r"\s+", " ", q).strip()
    return q[:MAX_QUERY_CHARS]
