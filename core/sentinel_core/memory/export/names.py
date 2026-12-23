"""記憶の文を、Windows でも使えるファイル名に直す。"""

from __future__ import annotations

import re
import unicodedata

# ファイル名の長さ。Windows のパスの上限(260字)に、深いフォルダでも収まるように短めにする
MAX_CHARS = 40

# Windows で使えない文字と、[[リンク]] が途中で切れてしまう文字([ ] # ^ |)
_BAD = re.compile(r'[<>:"/\\|?*\[\]#^\x00-\x1f\x7f]')
# Windows が機器の名前として予約していて、拡張子を付けてもファイルにできない名前
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", re.IGNORECASE)


def safe_name(text: str) -> str:
    """ファイル・フォルダの名前(拡張子なし)にする。使えない文字は空白にし、長ければ切る。"""
    # 「が」などの表し方を1つにそろえる(見た目が同じ別のファイルができないように)
    name = _BAD.sub(" ", unicodedata.normalize("NFC", text))
    name = re.sub(r"\s+", " ", name).strip()
    if len(name) > MAX_CHARS:
        name = name[: MAX_CHARS - 1].rstrip() + "…"
    # 先頭の . は隠しファイルになり、末尾の . と空白は Windows が勝手に消す
    name = name.strip(". ")
    if _RESERVED.match(name):
        name = f"_{name}"
    return name or "名前なし"
