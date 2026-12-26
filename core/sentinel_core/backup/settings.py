"""バックアップの設定。調整値は config.yaml、置き場所などは歯車(kv の「backup.<名前>」)。"""

from __future__ import annotations

import json
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Protocol

from sentinel_core.db import new_id

PREFIX = "backup."


@dataclass(frozen=True)
class BackupConfig:
    """config.yaml の backup:(意味は MAINTENANCE.md「記憶のバックアップ」)。"""

    check_minutes: float = 10
    startup_grace_minutes: float = 10
    min_interval_hours: float = 20
    keep_daily: int = 7
    keep_weekly: int = 4
    keep_monthly: int = 12
    warn_after_days: float = 3
    extra_max_mb: float = 500
    offsite_days: float = 7
    offsite_keep: int = 1

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> BackupConfig:
        # 知らない名前は無視する(古い config.yaml が残っていても動くように)
        return cls(**{f.name: d[f.name] for f in fields(cls) if f.name in d})


class KV(Protocol):
    def get_state(self, key: str) -> str | None: ...

    def set_state(self, key: str, value: str) -> None: ...


class BackupSettings:
    def __init__(self, kv: KV, data_dir: Path) -> None:
        self._kv = kv
        self._data_dir = data_dir

    def _get(self, name: str) -> str:
        return (self._kv.get_state(PREFIX + name) or "").strip()

    def _json(self, name: str) -> Any:
        """JSON で入れた値。壊れていたら無かったことにする。"""
        try:
            return json.loads(self._get(name) or "null")
        except ValueError:
            return None

    def folder(self) -> Path | None:
        """置き場所。決めるまでは None で、自動でも取らない(知らないうちに写しができないように)。"""
        chosen = self._get("dir")
        return Path(chosen) if chosen else None

    def auto(self) -> bool:
        return self._get("auto") != "0"  # 初めはオン(ただし置き場所を決めてから働く)

    def extra_dirs(self) -> list[Path]:
        """一緒に守るフォルダ(人格の元データなど)。"""
        got = self._json("extra_dirs")
        return [Path(p) for p in got if isinstance(p, str)] if isinstance(got, list) else []

    def offsite_folder(self) -> Path | None:
        """PC の外へのコピーの置き場所(OneDrive・USB メモリなど)。"""
        chosen = self._get("offsite_dir")
        return Path(chosen) if chosen else None

    def offsite(self) -> bool:
        """外にも置くか。暗号化していても記憶が PC の外へ出るので、初めはオフ。"""
        return self._get("offsite") == "1"

    def db_id(self) -> str:
        """この記憶データの印。

        同じ置き場所に、別の記憶データ(作り直した DB・開発用の DB)のバックアップがあっても、
        それを「古い分」として消さないために使う。戻した記憶は前と同じ印を持つ。
        """
        got = self._get("db_id")
        if not got:
            got = new_id()
            self._kv.set_state(PREFIX + "db_id", got)
        return got

    def record(self, name: str) -> dict[str, Any] | None:
        """結果の控え(last = 前回 / last_ok = 最後の成功 / last_restore = 前に戻した結果)。"""
        got = self._json(name)
        return got if isinstance(got, dict) else None

    def save_record(self, name: str, value: dict[str, Any] | None) -> None:
        self._kv.set_state(PREFIX + name, json.dumps(value, ensure_ascii=False))

    def update(self, patch: dict[str, Any]) -> None:
        """画面から来た変更を確かめて保存する。おかしな値は ValueError(何も保存しない)。"""
        writes: dict[str, str] = {}
        for name, value in patch.items():
            if name in ("auto", "offsite"):
                writes[name] = "1" if bool(value) else "0"
            elif name in ("dir", "offsite_dir"):
                text = str(value or "").strip()
                if text:
                    self._check_folder(Path(text))
                writes[name] = text
            elif name == "extra_dirs":
                if not isinstance(value, list):
                    raise ValueError("一緒に守るフォルダは一覧で指定してください")
                paths = list(dict.fromkeys(str(v).strip() for v in value if str(v).strip()))
                for p in paths:
                    if not Path(p).is_absolute():
                        raise ValueError(f"フルパス(C:\\... など)で指定してください: {p}")
                    if self._data_dir.resolve().is_relative_to(Path(p).resolve()):
                        raise ValueError("記憶の本体が入っているフォルダは選べません")
                writes[name] = json.dumps(paths, ensure_ascii=False)
            else:
                raise ValueError(f"知らない設定です: {name!r}")
        for name, text in writes.items():
            self._kv.set_state(PREFIX + name, text)

    def _check_folder(self, folder: Path) -> None:
        if not folder.is_absolute():
            raise ValueError("置き場所はフルパス(D:\\... など)で指定してください")
        # 記憶の本体と同じフォルダに置くと、まとめて消えたときに両方を失う
        if folder.resolve().is_relative_to(self._data_dir.resolve()):
            raise ValueError("記憶の本体があるフォルダの中には置けません。別の場所を選んでください")
