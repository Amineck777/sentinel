"""DB に入れる値の小さな部品(設計の健康診断 2026-11-30 の L1)。

id の作り方と、JSON の文字列で入れた列(source_message_ids など)の読み方を1か所にする。
db/store.py・記憶のグラフ・長期記憶・想起・整理が使う。
"""

from __future__ import annotations

import json
import uuid
from typing import Any


def new_id() -> str:
    """表の行の id(32 文字の 16 進数)。"""
    return uuid.uuid4().hex


def json_str_list(value: Any) -> list[str]:
    """JSON の配列を入れた列を、文字列の並びとして読む。空・壊れた値・配列でない値は []。"""
    try:
        data = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return [str(x) for x in data] if isinstance(data, list) else []
