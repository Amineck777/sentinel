"""道具の引数を JSON Schema(の小さな部分)で確かめる(ADR 0123 PR3)。

振り分け役(LLM)が作った引数は、そのまま信じずにここで確かめる。依存を増やさないため、
道具の宣言で使う範囲(object の properties / required、string・integer・number・boolean・
array、enum、maxLength)だけを見る。知らない引数は捨てる。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
}


@dataclass
class Checked:
    """確かめた結果。args は知らない引数を捨てて型を直したもの。"""

    args: dict[str, Any] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)  # 必須なのに無い・空の引数
    problems: list[str] = field(default_factory=list)  # 型が違う・選べない値など

    @property
    def ok(self) -> bool:
        return not self.missing and not self.problems


def check_args(schema: dict[str, Any], args: Any) -> Checked:
    """args が schema(type: object)に合うかを確かめる。"""
    out = Checked()
    if not isinstance(args, dict):
        args = {}
    props: dict[str, Any] = schema.get("properties") or {}
    for name, value in args.items():
        prop = props.get(name)
        if prop is None or value is None:
            continue  # 知らない引数・null は捨てる
        fixed = _coerce(prop, value)
        if fixed is _BAD:
            out.problems.append(f"{name} の形が違います")
            continue
        if "enum" in prop and fixed not in prop["enum"]:
            out.problems.append(f"{name} は {' / '.join(map(str, prop['enum']))} のどれかです")
            continue
        if isinstance(fixed, str):
            fixed = fixed.strip()
            limit = prop.get("maxLength")
            if isinstance(limit, int) and len(fixed) > limit:
                out.problems.append(f"{name} が長すぎます")
                continue
        out.args[name] = fixed
    for name in schema.get("required") or []:
        value = out.args.get(name)
        if value is None or value == "" or value == []:
            out.missing.append(str(name))
    return out


class _Bad:
    pass


_BAD = _Bad()


def _coerce(prop: dict[str, Any], value: Any) -> Any:
    """宣言の型に合わせる。小さいモデルは数を "5" と書くことがあるので、数だけは文字から直す。"""
    kind = prop.get("type")
    if kind is None:
        return value
    if kind in ("integer", "number") and isinstance(value, str):
        try:
            num = float(value.strip())
        except ValueError:
            return _BAD
        return int(num) if kind == "integer" and num.is_integer() else num
    if kind in ("integer", "number") and isinstance(value, bool):
        return _BAD  # True は数ではない
    if kind == "integer" and isinstance(value, float):
        return int(value) if value.is_integer() else _BAD
    allowed = _TYPES.get(str(kind))
    if allowed is not None and not isinstance(value, allowed):
        return _BAD
    return value
