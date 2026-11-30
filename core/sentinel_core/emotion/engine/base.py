"""疑似感情の係の土台: 時刻の形、DB への接続、キャラごとの体の設定。"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sentinel_core.emotion import body
from sentinel_core.emotion.body import BodyParams

log = logging.getLogger("sentinel.affect")


# DB に入れる時刻の形(memory/store.py の now_iso と同じ。UTC・秒精度)
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def to_iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime(_TIME_FORMAT)


def from_iso(text: str) -> datetime:
    return datetime.strptime(text, _TIME_FORMAT).replace(tzinfo=UTC)


def utcnow() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


class EngineBase:
    """AffectEngine の土台(DB の場所・時計・キャラごとの体の設定)。"""

    def __init__(
        self,
        db_path: Path,
        params_for: Callable[[str], BodyParams | None],
        *,
        enabled: bool = True,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        """params_for: キャラ ID からそのキャラの体の性質を返す(Pack が無ければ None)。
        clock: 今の時刻(テストで時間を進めるために差し替えられる)。"""
        self._path = db_path
        self._params_for = params_for
        self._enabled = enabled
        self._clock = clock

    @property
    def enabled(self) -> bool:
        return self._enabled

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        # with 1回 = 1トランザクション。抜けるときに確定(例外なら取り消し)して閉じる
        with closing(sqlite3.connect(self._path)) as c:
            c.row_factory = sqlite3.Row
            with c:
                yield c

    def _params(self, character_id: str | None) -> BodyParams | None:
        if not self._enabled or not character_id:
            return None  # 汎用モード・無効なら体の層を持たない
        return self._params_for(character_id)


def params_resolver(
    affect_of: Callable[[str], Mapping[str, Any] | None],
    rhythm: Mapping[str, Any],
) -> Callable[[str], BodyParams | None]:
    """キャラ ID → BodyParams を作る関数を返す。Pack が無い・壊れているキャラは None。

    affect_of はキャラの affect: 欄を返す(Pack が無ければ None、欄が無ければ {})。
    """

    def resolve(character_id: str) -> BodyParams | None:
        affect = affect_of(character_id)
        if affect is None:
            return None
        return body.params_from(affect, rhythm)

    return resolve
