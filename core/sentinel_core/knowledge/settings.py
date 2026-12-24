"""知識の設定(歯車「記憶と知識」)と、前回の読み直しの結果。kv に「knowledge.<名前>」で置く。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Protocol

_PREFIX = "knowledge."
# always(毎回探し、近いときだけ使う)/ on_request(「メモを見て」と頼んだときだけ)/ off
MODES = ("always", "on_request", "off")


class KV(Protocol):
    def get_state(self, key: str) -> str | None: ...

    def set_state(self, key: str, value: str) -> None: ...


class KnowledgeSettings:
    def __init__(self, kv: KV) -> None:
        self._kv = kv

    def _get(self, name: str) -> str:
        return self._kv.get_state(_PREFIX + name) or ""

    def _json(self, name: str) -> Any:
        try:
            return json.loads(self._get(name) or "null")
        except ValueError:
            return None  # 壊れていたら無かったことにする

    def roots(self) -> list[Path]:
        got = self._json("roots")
        return [Path(p) for p in got if isinstance(p, str)] if isinstance(got, list) else []

    def mode(self) -> str:
        got = self._get("mode")
        return got if got in MODES else "always"

    def last(self) -> dict[str, Any] | None:
        got = self._json("last")
        return got if isinstance(got, dict) else None

    def save_last(self, result: dict[str, Any]) -> None:
        self._kv.set_state(_PREFIX + "last", json.dumps(result, ensure_ascii=False))

    def rule(self) -> str:
        """前回の分け方の印。変わっていたら、変わっていないファイルも分け直す。"""
        return self._get("rule")

    def save_rule(self, rule: str) -> None:
        self._kv.set_state(_PREFIX + "rule", rule)

    def update(self, patch: dict[str, Any]) -> bool:
        """画面から来た変更を確かめて保存する。おかしな値は ValueError(何も保存しない)。

        戻り値は、フォルダの一覧が変わったか(変わったら読み直しが要る)。
        """
        writes: dict[str, str] = {}
        for name, value in patch.items():
            if name == "mode":
                if value not in MODES:
                    raise ValueError(f"知らない使い方です: {value!r}")
                writes[name] = value
            elif name == "roots":
                writes[name] = json.dumps(_clean_roots(value), ensure_ascii=False)
            else:
                raise ValueError(f"知らない設定です: {name!r}")
        changed = "roots" in writes and writes["roots"] != self._get("roots")
        for name, text in writes.items():
            self._kv.set_state(_PREFIX + name, text)
        return changed


def _clean_roots(value: Any) -> list[str]:
    """フォルダの一覧を確かめる。同じ場所と、ほかのフォルダの中にある場所は1つにまとめる
    (同じファイルを二度読まないため)。"""
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError("フォルダの一覧の形が違います")
    paths = [Path(os.path.normpath(v.strip())) for v in value if v.strip()]
    for p in paths:
        if not p.is_absolute():
            raise ValueError("フォルダはフルパス(C:\\... など)で指定してください")
        if p == Path(p.anchor):
            raise ValueError("ドライブ全体は選べません。メモの入ったフォルダを選んでください")
    out: list[Path] = []
    for p in paths:
        if any(p == q or q in p.parents for q in out):
            continue
        out = [q for q in out if p not in q.parents] + [p]
    return [str(p) for p in out]
