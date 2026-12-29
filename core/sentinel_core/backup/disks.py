"""2つの場所が同じ1台のディスクかを調べる(Windows)。

C と D が1台のディスクを分けただけなら、そのディスクが壊れると両方を失う。
バックアップの置き場所に選んだとき、歯車で注意を出すために使う。
"""

from __future__ import annotations

import logging
import struct
import sys
from pathlib import Path

import psutil  # type: ignore[import-untyped]

log = logging.getLogger("sentinel.backup")

FOLDER_NAME = "エヴァのバックアップ"
# ドライブが何番のディスクの上にあるかを聞く番号(IOCTL_STORAGE_GET_DEVICE_NUMBER)
_GET_DEVICE_NUMBER = 0x2D1080


def disk_number(path: Path) -> int | None:
    """その場所があるディスクの番号。分からなければ None(Windows 以外・ネットワークの場所など)。"""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    drive = path.drive
    if len(drive) != 2:  # 「C:」の形だけ。\\サーバー\共有 は調べられない
        return None
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    k32.DeviceIoControl.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPVOID,
    ]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    # 読み書きの権利を求めずに開く(0)ので、管理者でなくても聞ける(3 = 共有、3 = 既存を開く)
    handle = k32.CreateFileW(f"\\\\.\\{drive}", 0, 3, None, 3, 0, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        return None
    try:
        out = ctypes.create_string_buffer(12)  # 種類・ディスク番号・区画番号(4バイトずつ)
        size = wintypes.DWORD()
        ok = k32.DeviceIoControl(
            handle, _GET_DEVICE_NUMBER, None, 0, out, 12, ctypes.byref(size), None
        )
        if not ok:
            return None
        return int(struct.unpack("<LLL", out.raw)[1])
    finally:
        k32.CloseHandle(handle)


def same_disk(a: Path, b: Path) -> bool:
    """同じ1台の上にあると分かったときだけ True(分からなければ、うるさく言わない)。"""
    if sys.platform == "win32" and a.drive and a.drive.lower() == b.drive.lower():
        return True
    na, nb = disk_number(a), disk_number(b)
    return na is not None and na == nb


def suggest_folder(data_dir: Path) -> Path | None:
    """置き場所のおすすめ。記憶と違うディスクにある、固定のドライブを選ぶ。無ければ None。"""
    if sys.platform != "win32":
        return None
    try:
        drives = [Path(p.mountpoint) for p in psutil.disk_partitions() if "fixed" in p.opts]
    except OSError:
        log.warning("ドライブの一覧を読めませんでした", exc_info=True)
        return None
    others = [d for d in drives if not same_disk(d, data_dir)]
    return others[0] / FOLDER_NAME if others else None
