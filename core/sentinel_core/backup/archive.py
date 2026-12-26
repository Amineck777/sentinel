"""バックアップ1回分の ZIP を作る・読む・確かめる。

中身:
- manifest.json              目録(いつ・DB の版・件数・ファイルごとの大きさと指紋)
- db/sentinel.db             記憶の本体
- data/config.yaml, data/characters/…  設定と、読み込んだ人格
- training/…                 夜の振り返りで書き出した学習データの候補
- shell/shell-settings.json  画面(シェル)の設定
- extra/0/…                  一緒に守るフォルダ(元の場所は目録の extra にある)

ZIP にするのは、アプリが動かなくなっても Windows だけで中身を取り出せるようにするため。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any

from sentinel_core import __version__
from sentinel_core.db import copy_db, now_iso

log = logging.getLogger("sentinel.backup")

MANIFEST = "manifest.json"
DB_ENTRY = "db/sentinel.db"
FORMAT = 1
_CHUNK = 1024 * 1024
# 名前: eva-<記憶データの印の先頭8字>-<取った時刻(PC の時刻)>.zip。この形のファイルだけを扱う
_NAME = re.compile(r"^eva-([0-9a-f]{8})-(\d{8}-\d{6})\.zip$")
_STAMP = "%Y%m%d-%H%M%S"
# 一緒に守るフォルダの中で、写さないもの(作り直せる・Git の側で守られている)
_SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv"}


class BackupError(Exception):
    """取れなかった・戻せなかった(画面にそのまま見せる文を持つ)。"""


@dataclass(frozen=True)
class Archive:
    """置き場所にある1回分。"""

    path: Path
    db_key: str
    taken: datetime  # PC の時刻(時差の印なし)

    @property
    def name(self) -> str:
        return self.path.name


@dataclass
class Sources:
    """写すもの。(ZIP の中の名前, 元のファイル) の並びと、目録に書くこと。"""

    files: list[tuple[str, Path]] = field(default_factory=list)
    extra: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def find(folder: Path, db_id: str | None = None) -> list[Archive]:
    """置き場所にあるバックアップ(新しい順)。db_id を渡せば、その記憶データの分だけ。"""
    out = []
    for p in folder.iterdir() if folder.is_dir() else ():
        m = _NAME.match(p.name)
        if m and p.is_file() and (db_id is None or m[1] == db_id[:8]):
            try:
                out.append(Archive(p, m[1], datetime.strptime(m[2], _STAMP)))
            except ValueError:  # 20261399 のような、ありえない日付
                continue
    return sorted(out, key=lambda a: a.taken, reverse=True)


def is_link(path: Path) -> bool:
    """リンクか(Windows の「ジャンクション」も含む)。先をたどると終わらないことがある。"""
    junction = getattr(os.path, "isjunction", None)  # Python 3.12 から
    return path.is_symlink() or (junction is not None and bool(junction(path)))


def walk(root: Path, skip: Path | None = None) -> Iterator[Path]:
    """フォルダの中のファイル(リンクの先・作り直せるもの・skip の中は除く)。"""
    for base, dirs, names in os.walk(root):
        here = Path(base)
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in _SKIP_DIRS and not is_link(here / d) and (here / d).resolve() != skip
        )
        for n in sorted(names):
            p = here / n
            if p.is_file() and not p.is_symlink():
                yield p


def snapshot(db: Path, dest: Path) -> dict[str, int]:
    """記憶の本体を写して検査し、件数を数える。傷んでいたら BackupError。"""
    try:
        copy_db(db, dest)
        with closing(sqlite3.connect(dest)) as c:
            check = c.execute("PRAGMA integrity_check").fetchone()[0]
            if check != "ok":
                raise BackupError(f"記憶のファイルが傷んでいます: {check}")
            return count(c)
    except sqlite3.DatabaseError as e:
        raise BackupError(f"記憶を写せませんでした: {e}") from e


def count(c: sqlite3.Connection) -> dict[str, int]:
    """画面で今の記憶と比べるための件数。古い版に無い表は 0 と数える。"""
    out = {}
    for key, table in (("messages", "messages"), ("facts", "facts"), ("episodes", "episodes")):
        try:
            out[key] = int(c.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
        except sqlite3.OperationalError:
            out[key] = 0
    out["schema"] = int(c.execute("PRAGMA user_version").fetchone()[0])
    return out


def write(folder: Path, db_id: str, db_copy: Path, counts: dict[str, int], src: Sources) -> Archive:
    """ZIP を作り、読み直して確かめてから正式な名前にする。"""
    folder.mkdir(parents=True, exist_ok=True)
    _sweep(folder)
    size = db_copy.stat().st_size + sum(p.stat().st_size for _, p in src.files if p.exists())
    if shutil.disk_usage(folder).free < size + 50 * _CHUNK:  # 圧縮が効かなかったときでも足りる量
        raise BackupError("置き場所の空きが足りません")
    taken = datetime.now().replace(microsecond=0)
    while (path := folder / f"eva-{db_id[:8]}-{taken:{_STAMP}}.zip").exists():
        taken += timedelta(seconds=1)  # 同じ秒に2回取ったとき
    temp = folder / f".{path.name}.tmp"
    try:
        manifest = _fill(temp, db_id, db_copy, counts, src)
        verify(temp, manifest)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return Archive(path, db_id[:8], taken)


def _fill(
    temp: Path, db_id: str, db_copy: Path, counts: dict[str, int], src: Sources
) -> dict[str, Any]:
    files: dict[str, dict[str, Any]] = {}
    with open(temp, "wb") as raw:
        with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as z:
            for name, path in [(DB_ENTRY, db_copy), *src.files]:
                try:
                    f = open(path, "rb")  # noqa: SIM115 (開けないときだけ飛ばすため、with と分ける)
                except OSError as e:
                    if name == DB_ENTRY:
                        raise
                    # ほかのアプリが使っているファイルなど。1つのために全部をあきらめない
                    src.warnings.append(f"読めなかったので入れていません: {path}({e.strerror})")
                    continue
                with f, z.open(name, "w", force_zip64=True) as out:
                    digest, size = hashlib.sha256(), 0
                    while block := f.read(_CHUNK):
                        digest.update(block)
                        size += len(block)
                        out.write(block)
                files[name] = {"size": size, "sha256": digest.hexdigest()}
            manifest = {
                "format": FORMAT,
                "app": __version__,
                "at": now_iso(),
                "db_id": db_id,
                "counts": counts,
                "extra": src.extra,
                "files": files,
            }
            z.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=1))
        # ディスクに書き終わってから読み直す(電源が落ちても、名前だけの空のファイルにしない)
        raw.flush()
        os.fsync(raw.fileno())
    return manifest


def _sweep(folder: Path) -> None:
    """前の回が途中で止まったときの書きかけを片付ける。"""
    for p in folder.glob(".eva-*.zip.tmp"):
        p.unlink(missing_ok=True)


def read_manifest(path: Path) -> dict[str, Any]:
    """目録だけを読む(一覧に件数を出すため。中身は確かめない)。"""
    try:
        with zipfile.ZipFile(path) as z:
            got = json.loads(z.read(MANIFEST))
        files = got["files"]
        if not isinstance(files, dict) or DB_ENTRY not in files:
            raise ValueError("記憶の本体が目録にありません")
        for name in files:
            safe_entry(name)
        if int(got["format"]) > FORMAT:
            raise BackupError("新しい版のアプリで取ったバックアップなので、読めません")
        return dict(got)
    except (OSError, zipfile.BadZipFile, zlib.error, KeyError, ValueError, TypeError) as e:
        raise BackupError(f"バックアップを読めません: {path.name}({e})") from e


def verify(path: Path, manifest: dict[str, Any]) -> None:
    """全部のファイルを読み直し、目録の指紋と合うかを確かめる。"""
    try:
        with zipfile.ZipFile(path) as z:
            for name, want in manifest["files"].items():
                with z.open(name) as f:
                    digest = hashlib.sha256()
                    while block := f.read(_CHUNK):
                        digest.update(block)
                    if digest.hexdigest() != want["sha256"]:
                        raise BackupError(f"バックアップの中身が壊れています: {name}")
    except (OSError, zipfile.BadZipFile, zlib.error, KeyError) as e:
        raise BackupError(f"バックアップの中身が壊れています: {path.name}({e})") from e


def safe_entry(name: str) -> PurePosixPath:
    """ZIP の中の名前が、取り出す先の外を指していないか(細工された ZIP への用心)。"""
    p = PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts or "\\" in name or ":" in name:
        raise ValueError(f"おかしな名前のファイルが入っています: {name}")
    return p


def extract(path: Path, name: str, dest: Path) -> None:
    """1つのファイルを取り出す。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path) as z, z.open(name) as f, open(dest, "wb") as out:
        shutil.copyfileobj(f, out, _CHUNK)
        out.flush()
        os.fsync(out.fileno())
