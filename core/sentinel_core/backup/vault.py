"""PC の外に置くコピーの暗号化(ADR 0132)。バックアップの ZIP を、合言葉で開く1ファイルにする。

ファイルの形:
    印(8) + 塩(16) + 番号の頭(7) + かたまり × n(それぞれ 暗号文 最大1MB + 確かめの印 16)

- 鍵は合言葉と塩から scrypt で作る。わざと時間とメモリを使う計算なので、ファイルを手に入れた人が
  合言葉を片っ端から試すのを遅くできる
- 中身は AES-256-GCM で暗号化する。1ビットでも変わっていれば、開くときに分かる
- 大きな ZIP を一度にメモリに載せないよう、1MB ずつ分ける。かたまりごとの番号に「何番目か」と
  「最後か」を入れるので、入れ替えたり、途中で切り落としたりしても分かる

自分で暗号を考えず、部品は cryptography ライブラリのものだけを使う。
"""

from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from sentinel_core.backup.archive import Archive, BackupError

SUFFIX = ".evabackup"
MIN_PASSPHRASE = 12
_MAGIC = b"EVABKUP1"  # 作り方を変えるときは、最後の数字を上げる
_SALT, _PREFIX, _TAG = 16, 7, 16
_HEADER = len(_MAGIC) + _SALT + _PREFIX
_CHUNK = 1024 * 1024
# 中の ZIP と同じ名前にして、終わりだけ変える(eva-印-日時.evabackup)
_NAME = re.compile(r"^eva-([0-9a-f]{8})-(\d{8}-\d{6})\.evabackup$")
_STAMP = "%Y%m%d-%H%M%S"


def normalize(passphrase: str) -> str:
    """全角と半角の違いや前後の空白で「合言葉が違う」にならないようにそろえる。"""
    return unicodedata.normalize("NFKC", passphrase).strip()


def _key(passphrase: str, salt: bytes) -> bytes:
    # n=2^17 でメモリを約128MB 使う。1回なら1秒ほどで、総当たりには重い
    kdf = Scrypt(salt=salt, length=32, n=2**17, r=8, p=1)
    return kdf.derive(normalize(passphrase).encode("utf-8"))


def _nonce(prefix: bytes, index: int, last: bool) -> bytes:
    """かたまりの番号。同じ鍵で同じ番号を2度使わないことが、AES-GCM の決まり。"""
    return prefix + index.to_bytes(4, "big") + (b"\x01" if last else b"\x00")


def _chunks(f: BinaryIO, size: int) -> Iterator[tuple[int, bytes, bool]]:
    """(何番目, 中身, 最後か)。最後かどうかは、次が読めるかで決める。"""
    index, block = 0, f.read(size)
    while True:
        following = f.read(size)
        yield index, block, not following
        if not following:
            return
        index, block = index + 1, following


def encrypt(src: Path, dest: Path, passphrase: str) -> None:
    """src を暗号化して dest に書き、開き直して元と同じ中身になるかまで確かめる。"""
    salt, prefix = os.urandom(_SALT), os.urandom(_PREFIX)
    header = _MAGIC + salt + prefix
    cipher = AESGCM(_key(passphrase, salt))
    digest = hashlib.sha256()
    with open(src, "rb") as f, open(dest, "wb") as out:
        out.write(header)
        for index, block, last in _chunks(f, _CHUNK):
            digest.update(block)
            out.write(cipher.encrypt(_nonce(prefix, index, last), block, header))
        out.flush()
        os.fsync(out.fileno())
    check = hashlib.sha256()
    for block in _open(dest, passphrase):
        check.update(block)
    if check.digest() != digest.digest():
        raise BackupError("暗号化したコピーが、元と同じ中身になりませんでした")


def decrypt(src: Path, dest: Path, passphrase: str) -> None:
    """dest に元の ZIP を書く。合言葉が違う・壊れているなら BackupError(dest は残さない)。"""
    try:
        with open(dest, "wb") as out:
            for block in _open(src, passphrase):
                out.write(block)
    except BaseException:
        dest.unlink(missing_ok=True)  # 途中までの中身を、暗号化していない形で残さない
        raise


def _open(path: Path, passphrase: str) -> Iterator[bytes]:
    with open(path, "rb") as f:
        header = f.read(_HEADER)
        if len(header) < _HEADER or not header.startswith(_MAGIC):
            raise BackupError(f"暗号化したバックアップではないようです: {path.name}")
        salt = header[len(_MAGIC) : -_PREFIX]
        prefix = header[-_PREFIX:]
        cipher = AESGCM(_key(passphrase, salt))
        for index, block, last in _chunks(f, _CHUNK + _TAG):
            try:
                yield cipher.decrypt(_nonce(prefix, index, last), block, header)
            except InvalidTag as e:
                # 合言葉の違いと最初の破損は区別できない。2つめからは破損と言い切れる
                raise BackupError(
                    "合言葉が違うか、ファイルが壊れています"
                    if index == 0
                    else "ファイルが途中で壊れています"
                ) from e


def find(folder: Path, db_id: str) -> list[Archive]:
    """外の置き場所にある、この記憶データの分(新しい順)。"""
    out = []
    for p in folder.iterdir() if folder.is_dir() else ():
        m = _NAME.match(p.name)
        if m and p.is_file() and m[1] == db_id[:8]:
            try:
                out.append(Archive(p, m[1], datetime.strptime(m[2], _STAMP)))
            except ValueError:  # ありえない日付の名前
                continue
    return sorted(out, key=lambda a: a.taken, reverse=True)
