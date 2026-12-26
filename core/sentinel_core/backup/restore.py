"""記憶を前のバックアップに戻す(ADR 0131)。

動いている最中の DB は入れ替えられない(あちこちが開いている)ので、2段に分ける。

1. 予約(schedule / schedule_undo): 選んだ ZIP を確かめ、記憶の本体を {データの場所}/restore/ に出す
2. 入れ替え(apply_pending): 次の起動で、DB を開く前に行う

入れ替えの途中で電源が落ちても、次の起動で続きから終えられるように、段が進むたびに
restore/request.json に書く。入れ替える前の記憶は sentinel.db.before-restore に残し、取り消せる。

「完全に削除」した記憶は、古いバックアップの中には残っている。戻して生き返らないよう、
消した印(mem_deletions / mem_purged_messages)を今の DB から引き継いで、もう一度消す。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
from contextlib import closing, suppress
from pathlib import Path
from typing import Any

from sentinel_core.backup import archive
from sentinel_core.backup.archive import BackupError
from sentinel_core.backup.settings import PREFIX
from sentinel_core.db import SCHEMA_VERSION, Store, copy_db, now_iso
from sentinel_core.memory.graph import MemoryGraph
from sentinel_core.memory.graph.base import NotFoundError

log = logging.getLogger("sentinel.backup")

_DIR = "restore"
_REQUEST = "request.json"
_CARRY = "carry.json"


def pending_dir(data_dir: Path) -> Path:
    return data_dir / _DIR


def before_path(db: Path) -> Path:
    """入れ替える前の記憶(「戻す前に戻す」で使う)。"""
    return db.with_name(f"{db.name}.before-restore")


def pending(data_dir: Path) -> dict[str, Any] | None:
    """予約の中身。無ければ None。"""
    try:
        got = json.loads((pending_dir(data_dir) / _REQUEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None  # request.json は最後に書くので、無ければ予約は終わっていない
    return got if isinstance(got, dict) else None


def cancel(data_dir: Path) -> None:
    folder = pending_dir(data_dir)
    # 先に request.json を消す(途中で止まっても、半端な予約が残って入れ替わらないように)
    (folder / _REQUEST).unlink(missing_ok=True)
    shutil.rmtree(folder, ignore_errors=True)


def schedule(data_dir: Path, path: Path) -> dict[str, Any]:
    """ZIP の記憶に戻す予約をする。壊れている・新しすぎる ZIP は、ここで断る。"""
    manifest = archive.read_manifest(path)
    archive.verify(path, manifest)
    folder = _fresh(data_dir)
    db = folder / "sentinel.db"
    try:
        archive.extract(path, archive.DB_ENTRY, db)
    except OSError as e:
        raise BackupError(f"記憶を取り出せませんでした: {e}") from e
    _check_version(db)
    # 同じ記憶データの、いちばん新しいバックアップにある「消した印」も使う。
    # 今の DB が壊れている・新しい PC のときは、これだけが頼りになる
    marks = _empty_carry()
    newest = archive.find(path.parent, str(manifest["db_id"]))
    if newest and newest[0].path != path:
        temp = folder / "newest.db"
        try:
            archive.extract(newest[0].path, archive.DB_ENTRY, temp)
            marks = _read_carry(temp)
            marks["kv"] = {}  # 設定は引き継がない(今の DB のものを使う)
        except (OSError, KeyError, ValueError, sqlite3.DatabaseError):
            log.warning("最新のバックアップから、消した記憶の印を読めませんでした", exc_info=True)
        temp.unlink(missing_ok=True)
    return _request(folder, marks, {"kind": "backup", "name": path.name, "taken": manifest["at"]})


def schedule_undo(data_dir: Path, db: Path) -> dict[str, Any]:
    """「戻す前に戻す」の予約をする。"""
    src = before_path(db)
    if not src.is_file():
        raise BackupError("戻す前の記憶は残っていません")
    folder = _fresh(data_dir)
    try:
        copy_db(src, folder / "sentinel.db")
    except sqlite3.DatabaseError as e:
        raise BackupError(f"戻す前の記憶を読めませんでした: {e}") from e
    return _request(folder, _empty_carry(), {"kind": "undo"})


def _fresh(data_dir: Path) -> Path:
    cancel(data_dir)
    folder = pending_dir(data_dir)
    folder.mkdir(parents=True)
    return folder


def _request(folder: Path, marks: dict[str, Any], info: dict[str, Any]) -> dict[str, Any]:
    _save(folder / _CARRY, marks)
    request = {**info, "at": now_iso(), "stage": "asked"}
    _save(folder / _REQUEST, request)  # これが書けたら予約の完成
    return request


def _save(path: Path, value: Any) -> None:
    temp = path.with_suffix(".tmp")
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)


def _check_version(db: Path) -> None:
    try:
        with closing(sqlite3.connect(db)) as c:
            version = int(c.execute("PRAGMA user_version").fetchone()[0])
            check = c.execute("PRAGMA integrity_check").fetchone()[0]
    except sqlite3.DatabaseError as e:
        raise BackupError(f"バックアップの記憶を読めません: {e}") from e
    if version > SCHEMA_VERSION:
        raise BackupError("このバックアップは、今より新しい版のアプリの記憶なので戻せません")
    if check != "ok":
        raise BackupError(f"バックアップの記憶が傷んでいます: {check}")


# --- 引き継ぐもの(消した印と、バックアップの設定) ---


def _empty_carry() -> dict[str, Any]:
    return {"items": [], "messages": [], "kv": {}}


def _read_carry(db: Path) -> dict[str, Any]:
    out = _empty_carry()
    with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)) as c:
        with suppress(sqlite3.OperationalError):  # 古い版には無い表
            out["items"] = [
                list(r) for r in c.execute("SELECT item_type,item_id FROM mem_deletions")
            ]
        with suppress(sqlite3.OperationalError):
            out["messages"] = [
                r[0] for r in c.execute("SELECT message_id FROM mem_purged_messages")
            ]
        # 置き場所などは今のものを使い続ける。記憶データの印だけは、戻した記憶のものにする
        out["kv"] = dict(
            c.execute(
                "SELECT key,value FROM kv WHERE key LIKE ? AND key<>?",
                (f"{PREFIX}%", f"{PREFIX}db_id"),
            )
        )
    return out


def _merge(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    return {
        "items": [list(t) for t in {tuple(x) for x in a["items"] + b["items"]}],
        "messages": sorted({*a["messages"], *b["messages"]}),
        "kv": {**a["kv"], **b["kv"]},
    }


# --- 入れ替え(起動のとき) ---


def apply_pending(data_dir: Path, db: Path) -> bool:
    """予約があれば入れ替える。DB を開く前に呼ぶ。入れ替えたら True。

    失敗しても起動は止めない。入れ替える前の記憶のまま開き、理由を歯車に出す。
    """
    request = pending(data_dir)
    if request is None:
        return False
    folder = pending_dir(data_dir)
    ok, error = True, None
    try:
        _swap(folder, request, db)
    except Exception as e:  # どんな失敗でも、元の記憶でアプリを開けるようにする
        log.exception("記憶を戻せませんでした")
        ok, error = False, f"{type(e).__name__}: {e}"
        _put_back(folder, db)
    result = {**request, "at": now_iso(), "ok": ok, "error": error}
    result.pop("stage", None)
    result.pop("kept", None)
    cancel(data_dir)
    try:
        value = json.dumps(result, ensure_ascii=False)
        Store(db).set_state(f"{PREFIX}last_restore", value)
    except Exception:  # 記録できないだけなら続ける(DB が開けないなら、このあとの起動で分かる)
        log.exception("戻した結果を記録できませんでした")
    return ok


def _swap(folder: Path, request: dict[str, Any], db: Path) -> None:
    new = folder / "sentinel.db"
    if request["stage"] == "asked":
        carry = json.loads((folder / _CARRY).read_text(encoding="utf-8"))
        if db.is_file():
            kept = _keep_current(folder, db)
            request["kept"] = kept is not None
            carry = _merge(carry, kept or _empty_carry())
        _save(folder / _CARRY, carry)
        request["stage"] = "saved"  # ここから先は、今の記憶は before-restore にある(kept のとき)
        _save(folder / _REQUEST, request)
    if new.is_file():
        # 前の DB の書きかけ(WAL)が残っていると、新しい DB に混ざって壊れる
        for suffix in ("-wal", "-shm"):
            db.with_name(db.name + suffix).unlink(missing_ok=True)
        db.parent.mkdir(parents=True, exist_ok=True)
        os.replace(new, db)
    store = Store(db)  # 古い版なら、ここで今の版に移行する
    _carry_over(store, json.loads((folder / _CARRY).read_text(encoding="utf-8")))


def _keep_current(folder: Path, db: Path) -> dict[str, Any] | None:
    """今の記憶を before-restore に写し、引き継ぐものを読む。壊れていて写せなければ None。"""
    temp = folder / "current.db"
    temp.unlink(missing_ok=True)
    try:
        copy_db(db, temp)
        carry = _read_carry(temp)
    except sqlite3.DatabaseError:
        # 今の DB が壊れている(だから戻したい)とき。直せる見込みに備えて、そのままの形で残す
        log.warning("今の記憶は読めないので、壊れたまま別名で残します", exc_info=True)
        for suffix in ("", "-wal", "-shm"):
            src = db.with_name(db.name + suffix)
            if src.is_file():
                shutil.copy2(src, db.with_name(f"{db.name}.broken{suffix}"))
        return None
    os.replace(temp, before_path(db))
    return carry


def _put_back(folder: Path, db: Path) -> None:
    """入れ替えたあとで失敗したとき、元の記憶に戻す。"""
    request = pending(folder.parent)
    before = before_path(db)
    # まだ入れ替えていないなら、今の DB がそのまま元の記憶なので触らない
    if not request or request.get("stage") != "saved" or (folder / "sentinel.db").is_file():
        return
    # 元の記憶が壊れていて写せなかった回は、before-restore があっても前に戻したときの古いもの。
    # それで上書きせず、選んだ日の記憶のまま開く(元の記憶では、どのみちアプリを開けない)
    if request.get("kept") and before.is_file():
        for suffix in ("-wal", "-shm"):
            db.with_name(db.name + suffix).unlink(missing_ok=True)
        # 別名に写してから入れ替える(ここで止まっても、半分だけのファイルにならないように)
        temp = db.with_name(f"{db.name}.tmp")
        shutil.copy2(before, temp)
        os.replace(temp, db)


def _carry_over(store: Store, carry: dict[str, Any]) -> None:
    """完全に削除した記憶をもう一度消し、バックアップの設定を今のものにする。"""
    graph = MemoryGraph(store.path)
    for item_type, item_id in carry["items"]:
        with suppress(NotFoundError):  # このバックアップには入っていなかった
            graph.purge(item_type, item_id)
    with closing(sqlite3.connect(store.path)) as c, c:
        c.execute("PRAGMA secure_delete=ON")
        for m in carry["messages"]:
            c.execute("DELETE FROM messages WHERE id=?", (m,))
            c.execute(
                "INSERT OR IGNORE INTO mem_purged_messages(message_id,deleted_at) VALUES(?,?)",
                (m, now_iso()),
            )
        # 印そのものも引き継ぐ(次にまた古い日へ戻しても、生き返らないように)
        known = {r[0] for r in c.execute("SELECT item_id FROM mem_deletions")}
        for item_type, item_id in carry["items"]:
            if item_id not in known:
                c.execute(
                    "INSERT INTO mem_deletions(id,item_type,item_id,n_messages,deleted_at) "
                    "VALUES(lower(hex(randomblob(16))),?,?,0,?)",
                    (item_type, item_id, now_iso()),
                )
    for key, value in carry["kv"].items():
        store.set_state(key, value)
