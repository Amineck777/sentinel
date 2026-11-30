"""埋め込みベクトルの詰め方・ほどき方と距離。sqlite-vec の読み込み(読めなければ Python で計算)。"""

from __future__ import annotations

import math
import sqlite3
from array import array
from collections.abc import Sequence


def pack_vector(vec: Sequence[float]) -> bytes:
    """埋め込みを float32 の並びの BLOB にする(sqlite-vec が読む形と同じ)。"""
    return array("f", vec).tobytes()


def unpack_vector(blob: bytes) -> list[float]:
    a = array("f")
    a.frombytes(blob)
    return a.tolist()


def cosine_distance(a: Sequence[float], b: Sequence[float]) -> float:
    """sqlite-vec が使えないときの代わり(Python で計算。件数が少なければ十分速い)。"""
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 1.0
    return 1.0 - dot / (na * nb)


# 意味の検索で、有効な記憶だけを、今のキャラが思い出してよい範囲で読む SQL。
# 事実は全キャラ共有、出来事はそのキャラのものだけ(論点5)。:episodes=0 なら出来事を除く
_VEC_ROWS = (
    "FROM memory_embeddings e "
    "LEFT JOIN facts f ON e.item_type='fact' AND f.id=e.item_id "
    "LEFT JOIN episodes ep ON e.item_type='episode' AND ep.id=e.item_id "
    "WHERE e.model=:model AND e.dim=:dim AND ("
    " (e.item_type='fact' AND f.status='active') OR "
    " (:episodes=1 AND e.item_type='episode' AND ep.status='active' "
    "  AND (:any_character=1 OR ep.character_id IS :character_id)))"
)


def _load_sqlite_vec(c: sqlite3.Connection) -> bool:
    """接続に sqlite-vec を読み込む。読み込めなければ False(意味の検索は Python で続ける)。"""
    try:
        import sqlite_vec

        c.enable_load_extension(True)
        try:
            sqlite_vec.load(c)
        finally:
            c.enable_load_extension(False)  # ほかの拡張を勝手に読み込ませない
    except Exception:
        return False
    return True
