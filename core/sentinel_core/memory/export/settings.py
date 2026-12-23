"""書き出しの設定(歯車「記憶と知識」)と、前回の結果。kv に「memory_export.<名前>」で置く。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Protocol

from sentinel_core.db import new_id
from sentinel_core.tools.files.roots import default_root

_PREFIX = "memory_export."
# 既定の書き出し先は「ドキュメント\エヴァ\記憶」
DEFAULT_SUBFOLDER = "記憶"
# パスのどこかにこの名前のフォルダがあれば、クラウドと同期している見込み(小文字で前方一致)
_CLOUD_PREFIXES = (
    "onedrive",
    "dropbox",
    "google drive",
    "googledrive",
    "マイドライブ",
    "my drive",
    "iclouddrive",
    "icloud drive",
    "box sync",
)


class KV(Protocol):
    def get_state(self, key: str) -> str | None: ...

    def set_state(self, key: str, value: str) -> None: ...


class ExportSettings:
    def __init__(self, kv: KV) -> None:
        self._kv = kv

    def _get(self, name: str) -> str:
        return (self._kv.get_state(_PREFIX + name) or "").strip()

    def folder(self) -> Path:
        chosen = self._get("dir")
        return Path(chosen) if chosen else default_root() / DEFAULT_SUBFOLDER

    def ready(self) -> bool:
        """書き出し先を決めてあるか(選んだ、または既定の場所へ一度でも手で書き出した)。

        決めるまでは夜に自動で書き出さない。記憶はとても個人的なので、知らないうちに
        読めるファイルができていることがないようにするため。
        """
        return bool(self._get("dir")) or self._get("used") == "1"

    def nightly(self) -> bool:
        return self._get("nightly") != "0"  # 初めはオン(ただし ready になってから働く)

    def mark_used(self) -> None:
        self._kv.set_state(_PREFIX + "used", "1")

    def db_id(self) -> str:
        """この記憶データ(DB)の印。別のデータで書き出したフォルダと取り違えないために使う。"""
        got = self._get("db_id")
        if not got:
            got = new_id()
            self._kv.set_state(_PREFIX + "db_id", got)
        return got

    def last(self) -> dict[str, Any] | None:
        """前回の結果(歯車に出す)。壊れていたら無かったことにする。"""
        try:
            got = json.loads(self._get("last") or "null")
        except ValueError:
            return None
        return got if isinstance(got, dict) else None

    def save_last(self, result: dict[str, Any]) -> None:
        self._kv.set_state(_PREFIX + "last", json.dumps(result, ensure_ascii=False))

    def to_json(self) -> dict[str, Any]:
        folder = self.folder()
        return {
            "dir": str(folder),
            "dir_default": str(default_root() / DEFAULT_SUBFOLDER),
            "nightly": self.nightly(),
            "ready": self.ready(),
            "warnings": folder_warnings(folder),
            "last": self.last(),
        }

    def update(self, patch: dict[str, Any]) -> None:
        """画面から来た変更を確かめて保存する。おかしな値は ValueError(何も保存しない)。"""
        writes: dict[str, str] = {}
        for name, value in patch.items():
            if name == "nightly":
                writes[name] = "1" if bool(value) else "0"
            elif name == "dir":
                text = str(value or "").strip()
                if text and not Path(text).is_absolute():
                    raise ValueError("書き出し先はフルパス(C:\\... など)で指定してください")
                writes[name] = text
            else:
                raise ValueError(f"知らない設定です: {name!r}")
        for name, text in writes.items():
            self._kv.set_state(_PREFIX + name, text)


def folder_warnings(folder: Path) -> list[str]:
    """選んだ場所の注意: git(うっかり公開)とクラウド(外へ送られる)。止めずに知らせるだけ。"""
    found: list[str] = []
    places = [folder, *folder.parents]
    if any(_exists(p / ".git") for p in places):
        found.append("git")
    if any(p.name.lower().startswith(_CLOUD_PREFIXES) for p in places):
        found.append("cloud")
    return found


def _exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:  # 読めない場所・外れているドライブ
        return False
