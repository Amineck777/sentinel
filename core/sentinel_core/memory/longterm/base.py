"""長期記憶の土台: DB への接続(_tx・_vec_tx)。各 Mixin はこのクラスを親にする。"""

from __future__ import annotations

import logging
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from sentinel_core.memory.longterm.vectors import _load_sqlite_vec

log = logging.getLogger("sentinel.memory")


def _new_id() -> str:
    return uuid.uuid4().hex


class StoreBase:
    """LongTermStore の土台(DB の場所と接続)。"""

    def __init__(self, db_path: Path) -> None:
        # テーブルは Store(store.py)が起動時に版6まで作ってある前提。同じファイルを開く
        self._path = db_path
        # sqlite-vec(SQLite の拡張)を読み込めるか。最初に試したときに決める。
        # 読み込めない環境(拡張を禁止した Python など)では、距離を Python で計算する
        self._vec_ok: bool | None = None

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """接続を開き、ブロックの終わりで commit(例外なら rollback)して閉じる。"""
        with closing(sqlite3.connect(self._path)) as c, c:
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            yield c

    @contextmanager
    def _vec_tx(self) -> Iterator[tuple[sqlite3.Connection, bool]]:
        """_tx と同じだが、sqlite-vec を読み込んだ接続を渡す。(接続, 読み込めたか)。"""
        with self._tx() as c:
            ok = self._vec_ok is not False and _load_sqlite_vec(c)
            if self._vec_ok is None:
                self._vec_ok = ok
                if not ok:
                    log.warning(
                        "sqlite-vec を読み込めません。意味の検索の距離は Python で計算します"
                    )
            yield c, ok
