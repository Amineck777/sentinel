"""LLM の返事から JSON を取り出す(設計の健康診断 2026-11-30 の L1)。

記憶づくり(extractor)・関係の推定(inferrer)・整理(organizer)・話題の名前(topics)は、
どれも LLM に JSON で答えさせる。モデルは ```json ... ``` の囲みや前置きを付けることがあるので、
最初の { から最後の } までを読む。読めなければ、呼んだ側の例外の型で投げる。
"""

from __future__ import annotations

import json
from typing import Any


def json_object(text: str, error: type[Exception]) -> Any:
    """text の最初の { から最後の } までを JSON として読む。

    読めた値をそのまま返す(dict とは限らない。形の検査は呼ぶ側)。
    { と } が無い・JSON として読めないときは error(説明の文)を投げる。
    """
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise error(f"JSON が見つかりません: {text[:80]!r}")
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError as e:
        raise error(f"JSON として読めません: {e}") from e
