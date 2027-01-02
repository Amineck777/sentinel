"""つないだ先の道具の「形」を覚えておき、変わったら気づくための部品(ADR 0133)。

MCP の道具は相手のサーバーが定義するので、あとから中身が変わることがある。
つないだときの形を指紋(ハッシュ)にして覚え、違っていたらその道具だけ止めて、画面で確認を待つ。

説明文の言い回しは頻繁に直されるうえ、エヴァ(LLM)には見せていない。
動きに関わらないので指紋には入れず、引数の形と「読むだけか」などの目印だけを見る。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

# 引数の形のうち、人が読むためだけの欄。変わっても動きは同じなので見ない
_NOTES = {"description", "title", "x-google-enum-descriptions", "examples", "$comment"}
# 中身が「名前 → 形」の並びになる欄。この中の "description" などは欄の説明ではなく
# 引数の名前(例: 予定の説明文)なので、落としてはいけない
_NAMED = {"properties", "$defs", "definitions", "patternProperties"}


def _shape(schema: Any) -> Any:
    """引数の形(JSON Schema)から、説明の文だけを取り除く。"""
    if isinstance(schema, list):
        return [_shape(v) for v in schema]
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key in _NOTES:
            continue
        if key in _NAMED and isinstance(value, dict):
            out[key] = {name: _shape(v) for name, v in value.items()}
        else:
            out[key] = _shape(value)
    return out


def fingerprint(input_schema: dict[str, Any], hints: dict[str, Any]) -> str:
    """道具1つの指紋。hints は「読むだけ・消す」などの目印(annotations)。"""
    body = {
        "input": _shape(input_schema),
        "hints": {k: v for k, v in hints.items() if k != "title" and v is not None},
    }
    text = json.dumps(body, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def changed(pinned: dict[str, str], current: dict[str, str]) -> list[str]:
    """覚えた形と違う道具の名前(消えた道具も含む)。"""
    return sorted(name for name, mark in pinned.items() if current.get(name) != mark)
