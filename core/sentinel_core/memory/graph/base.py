"""記憶のグラフの土台: 表と列の決まり、エラー、ID、接続、1回の操作(Batch)、小さな道具。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# 変更を記録する対象と、その表。entity(人物・組織・場所・概念・目標)はノード表そのもの
TABLES = {"fact": "facts", "episode": "episodes", "entity": "mem_nodes", "edge": "mem_edges"}


# 事実・出来事の「文」の列(キーワード検索の索引と埋め込みは、この文から作る)
TEXT_COLUMN = {"fact": "content", "episode": "summary"}


# 記憶の窓で一覧・詳細・操作ができる種類
ITEM_TYPES = ("fact", "episode", "entity")


# entity の種類(ノードの kind)。人物・組織(会社・学校)・場所・概念(技術・分野・趣味)・目標
ENTITY_KINDS = ("person", "org", "place", "concept", "goal")


ORIGINS = ("stated", "extracted", "inferred", "confirmed")


# 画面で直せる列
EDITABLE = {
    "fact": {"content", "category", "importance", "expires_at", "pinned", "valid_from"},
    "episode": {"summary", "importance"},
    "entity": {"label", "kind", "aliases", "importance"},
}


# 取り消すときに「後から別の変更が入っていないか」を見る列(作ったものを取り消すとき)。
# 確かさ(confidence)や更新日時は、記憶づくりが「再確認した」ときにも変わるので見ない
_KEY_FIELDS = (
    "content",
    "summary",
    "label",
    "aliases",
    "status",
    "pinned",
    "superseded_by",
    "src",
    "dst",
    "type",
)


# 変更前後の比べ方で無視する列(変更のたびに必ず変わるため)
_SKIP_FIELDS = {"updated_at"}


# 中身を画面に出すときの長さの上限(変更の一覧で、長い出来事を短くする)
_PREVIEW_CHARS = 60


class GraphError(Exception):
    """記憶の操作ができなかった(画面にそのまま見せる文を持つ)。"""


class NotFoundError(GraphError):
    pass


class ConflictError(GraphError):
    """取り消そうとした変更のあとに、同じところへ別の変更が入っている。"""


def new_id() -> str:
    return uuid.uuid4().hex


@dataclass
class Batch:
    """1回の操作(まとめて取り消せる単位)。

    actor は誰の変更か: master(マスターが画面で)/ extractor(記憶づくり)/
    dedup(意味が同じ事実のまとめ)/ system(移行・突き合わせ)。
    """

    actor: str
    reason: str | None = None
    id: str = field(default_factory=new_id)


@contextmanager
def connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    """接続を開き、ブロックの終わりで commit(例外なら rollback)して閉じる。"""
    with closing(sqlite3.connect(db_path)) as c, c:
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        yield c


_ENTITY_IN = ",".join(f"'{k}'" for k in ENTITY_KINDS)


def aliases_of(c: sqlite3.Connection, node_id: str) -> list[str]:
    return [
        r[0]
        for r in c.execute(
            "SELECT alias FROM mem_aliases WHERE node_id=? ORDER BY alias", (node_id,)
        )
    ]


def item_text(item_type: str, row: dict[str, Any]) -> str:
    """記憶の文(事実の文・出来事の要約・ものの名前)。"""
    col = "label" if item_type == "entity" else TEXT_COLUMN.get(item_type, "")
    return str(row.get(col) or "")


def _short(text: str) -> str:
    return text if len(text) <= _PREVIEW_CHARS else text[: _PREVIEW_CHARS - 1] + "…"


def _json_list(value: Any) -> list[str]:
    try:
        data = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return [str(x) for x in data] if isinstance(data, list) else []


def _item_type_of(kind: str | None) -> str:
    if kind in ("fact", "episode"):
        return str(kind)
    return "entity" if kind else "fact"


def _check_type(item_type: str) -> str:
    if item_type not in ITEM_TYPES:
        raise GraphError("種類は fact / episode / entity のどれかです")
    return item_type


def _table(item_type: str) -> str:
    return TABLES[_check_type(item_type)]
