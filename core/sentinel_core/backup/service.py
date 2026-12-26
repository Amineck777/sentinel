"""バックアップの係。いつ取るかを見張り、取る・一覧・古い分を消す・戻す予約をまとめる(ADR 0131)。

いつ取るか:
- 夜の振り返りが終わった直後(その日の記憶が片付いた状態を残すため)
- 前の成功から min_interval_hours(20時間)たっていて、返事を作っていないとき
- 歯車の「今すぐ取る」

置き場所を決めるまでは、自動では取らない(知らないうちに記憶の写しができないように)。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sentinel_core.backup import archive, keep, restore
from sentinel_core.backup.archive import BackupError, Sources
from sentinel_core.backup.disks import same_disk, suggest_folder
from sentinel_core.backup.settings import BackupConfig, BackupSettings
from sentinel_core.db import Store
from sentinel_core.events import EventHub
from sentinel_core.memory.export.settings import folder_warnings

log = logging.getLogger("sentinel.backup")

_WORK = "backup_work"  # 記憶を写して検査する、作業用のフォルダ(終わったら消す)
_MB = 1024 * 1024
# 自動で取れなかったあと、次に試すまでの時間(ドライブが外れている間、10分ごとに騒がない)
_RETRY = timedelta(hours=1)
# 夜の振り返りの直前に手で取っていたら、続けて取らない
_NIGHT_GAP = timedelta(hours=1)


def utc_now() -> datetime:
    return datetime.now(UTC)


class BackupService:
    def __init__(
        self,
        store: Store,
        cfg: BackupConfig,
        *,
        data_dir: Path,
        training_dir: Callable[[], Path],
        shell_settings: Path | None = None,
        is_busy: Callable[[], bool] = lambda: False,
        hub: EventHub | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        """training_dir: 学習データの書き出し先(歯車で変わるので毎回聞く)。"""
        self._store = store
        self._cfg = cfg
        self._data_dir = data_dir
        self._training_dir = training_dir
        self._shell_settings = shell_settings
        self._is_busy = is_busy
        self._hub = hub
        self._clock = clock
        self._started_at = clock()
        self._retry_at: datetime | None = None
        self.settings = BackupSettings(store, data_dir)
        # ボタン・自動・完全削除が重なっても、同時に取ったり消したりしない
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None

    # --- 起動と終了 ---

    def start(self) -> None:
        if self._task is None and self._cfg.check_minutes > 0:
            self._task = asyncio.get_running_loop().create_task(self._loop())

    async def aclose(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self._cfg.check_minutes * 60)
            try:
                if self.due():
                    await self._auto()
            except Exception:  # 見張りの失敗でコアを落とさない
                log.exception("バックアップの見張りで予期しないエラー")

    # --- いつ取るか ---

    def _since_ok(self) -> timedelta | None:
        """今の置き場所へ最後に取れてからの時間。一度も無ければ None。"""
        last = self.settings.record("last_ok")
        if last is None or last.get("dir") != str(self.settings.folder()):
            return None  # 置き場所を変えたら、新しい場所にはまだ1つも無い
        return self._clock() - _parse(last["at"])

    def _wanted(self) -> bool:
        return self.settings.folder() is not None and self.settings.auto()

    def due(self) -> bool:
        now = self._clock()
        if not self._wanted() or self._is_busy() or self._lock.locked():
            return False
        if now - self._started_at < timedelta(minutes=self._cfg.startup_grace_minutes):
            return False
        if self._retry_at is not None and now < self._retry_at:
            return False
        since = self._since_ok()
        return since is None or since >= timedelta(hours=self._cfg.min_interval_hours)

    def overdue(self) -> bool:
        """自動で取るはずなのに、warn_after_days 日より長く取れていないか。"""
        if not self._wanted():
            return False
        since = self._since_ok()
        if since is None:
            started = self.settings.record("since")
            since = self._clock() - _parse(started["at"]) if started else timedelta()
        return since > timedelta(days=self._cfg.warn_after_days)

    async def after_reflection(self) -> None:
        """夜の振り返りが終わったときに呼ばれる。"""
        since = self._since_ok()
        if self._wanted() and (since is None or since >= _NIGHT_GAP):
            await self._auto()

    async def _auto(self) -> None:
        try:
            await self.run()
            self._retry_at = None
        except BackupError as e:
            self._retry_at = self._clock() + _RETRY
            log.warning("バックアップを取れませんでした: %s", e)

    # --- 取る ---

    async def run(self) -> dict[str, Any]:
        """今すぐ取る。取れなければ BackupError。結果は歯車に出すため控える。"""
        async with self._lock:
            return await self._run_locked()

    async def _run_locked(self) -> dict[str, Any]:
        folder = self.settings.folder()
        if folder is None:
            raise BackupError("置き場所を先に決めてください")
        try:
            # 数秒かかるので、チャットを止めないよう別スレッドで行う
            result = await asyncio.to_thread(self._take, folder)
        except (BackupError, OSError) as e:
            message = str(e) if isinstance(e, BackupError) else f"置き場所に書けません: {e}"
            self.settings.save_record(
                "last", {"at": self._now(), "dir": str(folder), "error": message}
            )
            await self._publish("failed")
            raise BackupError(message) from e
        self.settings.save_record("last", result)
        self.settings.save_record("last_ok", {"at": result["at"], "dir": result["dir"]})
        await self._publish("done")
        return result

    def _now(self) -> str:
        return self._clock().strftime("%Y-%m-%dT%H:%M:%SZ")

    async def _publish(self, status: str) -> None:
        """画面(チャット窓の知らせ)に、様子が変わったことだけ伝える。"""
        if self._hub is not None:
            await self._hub.publish({"type": "backup", "status": status})

    def _take(self, folder: Path) -> dict[str, Any]:
        work = self._data_dir / _WORK
        shutil.rmtree(work, ignore_errors=True)  # 前の回が途中で止まった残り
        work.mkdir(parents=True)
        try:
            copy = work / "sentinel.db"
            db_id = self.settings.db_id()
            counts = archive.snapshot(self._store.path, copy)
            src = self._sources(folder)
            made = archive.write(folder, db_id, copy, counts, src)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        # 新しい分が確かめられたときだけ、古い分を片付ける
        removed = self._tidy(folder, db_id)
        return {
            "at": self._now(),
            "dir": str(folder),
            "name": made.name,
            "size": made.path.stat().st_size,
            "counts": counts,
            "removed": removed,
            "warnings": src.warnings,
        }

    def _tidy(self, folder: Path, db_id: str) -> int:
        found = archive.find(folder, db_id)
        cfg = self._cfg
        kept = keep.to_keep(
            (a.taken for a in found), cfg.keep_daily, cfg.keep_weekly, cfg.keep_monthly
        )
        removed = 0
        for a in found:
            if a.taken not in kept:
                try:
                    a.path.unlink()
                    removed += 1
                except OSError:  # ほかのアプリで開いているなど。次の回にまた消す
                    log.warning("古いバックアップを消せませんでした: %s", a.path)
        return removed

    def _sources(self, folder: Path) -> Sources:
        """記憶の本体のほかに写すもの。"""
        src = Sources()
        config = self._data_dir / "config.yaml"
        if config.is_file():
            src.files.append(("data/config.yaml", config))
        self._add_tree(src, "data/characters", self._data_dir / "characters")
        training = self._training_dir()
        if training.is_dir():
            # 自分で選んだ書き出し先にはほかのファイルもあるかもしれないので、作ったものだけ
            for p in sorted(training.glob("lora_log_*.jsonl")):
                src.files.append((f"training/{p.name}", p))
        if self._shell_settings is not None and self._shell_settings.is_file():
            src.files.append(("shell/shell-settings.json", self._shell_settings))
        for i, root in enumerate(self.settings.extra_dirs()):
            if not root.is_dir():
                src.warnings.append(f"フォルダが見つかりません: {root}")
                continue
            files = list(archive.walk(root, skip=folder.resolve()))
            size = sum(p.stat().st_size for p in files)
            if size > self._cfg.extra_max_mb * _MB:
                # 黙って何十 GB も写さない。記憶の本体は取り、このフォルダだけ外して知らせる
                src.warnings.append(f"大きすぎるので入れていません({size // _MB} MB): {root}")
                continue
            src.extra.append({"key": f"extra/{i}", "path": str(root)})
            src.files += [(f"extra/{i}/{p.relative_to(root).as_posix()}", p) for p in files]
        return src

    @staticmethod
    def _add_tree(src: Sources, prefix: str, root: Path) -> None:
        if root.is_dir():
            src.files += [
                (f"{prefix}/{p.relative_to(root).as_posix()}", p) for p in archive.walk(root)
            ]

    # --- 完全に削除したあと ---

    async def after_purge(self) -> dict[str, Any]:
        """古いバックアップからも消す(人が削除の画面で選んだときだけ)。

        新しい1つを取って確かめてから、それより前の分・戻す前の記憶・版を上げる前の写しを消す。
        新しい1つが取れなければ、何も消さずに BackupError。
        """
        async with self._lock:
            made = await self._run_locked()
            return {
                "removed": await asyncio.to_thread(self._drop_old, Path(made["dir"]), made["name"])
            }

    def _drop_old(self, folder: Path, newest: str) -> int:
        db = self._store.path
        targets = [a.path for a in archive.find(folder, self.settings.db_id()) if a.name != newest]
        targets += [restore.before_path(db), *db.parent.glob(f"{db.name}.bak-v*")]
        targets += db.parent.glob(f"{db.name}.broken*")
        removed = 0
        try:
            for p in targets:
                if p.is_file():
                    p.unlink()
                    removed += 1
        except OSError as e:
            raise BackupError(f"消せない古いバックアップがあります: {e}") from e
        restore.cancel(self._data_dir)  # 前の日に戻す予約があれば、その写しも消す
        return removed

    # --- 一覧と、戻す予約 ---

    async def items(self) -> list[dict[str, Any]]:
        folder = self.settings.folder()
        return await asyncio.to_thread(self._list, folder) if folder else []

    def _list(self, folder: Path) -> list[dict[str, Any]]:
        mine = self.settings.db_id()[:8]
        out = []
        for a in archive.find(folder):
            item: dict[str, Any] = {
                "name": a.name,
                "taken": a.taken.isoformat(),
                "size": a.path.stat().st_size,
                # 別の記憶データの分も見せる(新しい PC で、前の PC の記憶に戻すため)
                "mine": a.db_key == mine,
            }
            try:
                item["counts"] = archive.read_manifest(a.path)["counts"]
            except BackupError as e:
                item["error"] = str(e)
            out.append(item)
        return out

    async def schedule(self, name: str) -> dict[str, Any]:
        """name の回に戻す予約をする(入れ替わるのは次の起動)。"""
        folder = self.settings.folder()
        # 名前は一覧にあるものだけ受け付ける(置き場所の外のファイルを指せないように)
        found = {a.name: a.path for a in archive.find(folder)} if folder else {}
        if name not in found:
            raise BackupError("そのバックアップは見つかりません")
        async with self._lock:
            return await asyncio.to_thread(restore.schedule, self._data_dir, found[name])

    async def schedule_undo(self) -> dict[str, Any]:
        async with self._lock:
            return await asyncio.to_thread(restore.schedule_undo, self._data_dir, self._store.path)

    async def cancel_restore(self) -> None:
        async with self._lock:
            await asyncio.to_thread(restore.cancel, self._data_dir)

    # --- 歯車 ---

    def update(self, patch: dict[str, Any]) -> None:
        before = self.settings.folder()
        self.settings.update(patch)
        if self.settings.folder() != before:
            # 置き場所を決めた時刻から「何日も取れていない」を数える
            self.settings.save_record("since", {"at": self._now()})
            self._retry_at = None

    async def info(self) -> dict[str, Any]:
        """歯車に出す今の様子。眠っている HDD を起こすと数秒かかるので、別スレッドで調べる。"""
        return await asyncio.to_thread(self.to_json)

    def to_json(self) -> dict[str, Any]:
        folder = self.settings.folder()
        warnings = folder_warnings(folder) if folder else []
        if folder and same_disk(folder, self._data_dir):
            warnings.append("same_disk")
        suggested = suggest_folder(self._data_dir) if folder is None else None
        with closing(sqlite3.connect(self._store.path)) as c:
            now = archive.count(c)
        return {
            "dir": str(folder) if folder else None,
            "dir_suggested": str(suggested) if suggested else None,
            "auto": self.settings.auto(),
            "extra_dirs": [str(p) for p in self.settings.extra_dirs()],
            "warnings": warnings,
            "running": self._lock.locked(),
            "last": self.settings.record("last"),
            "last_ok": self.settings.record("last_ok"),
            "overdue": self.overdue(),
            "counts": now,
            "pending": restore.pending(self._data_dir),
            "can_undo": restore.before_path(self._store.path).is_file(),
            "last_restore": self.settings.record("last_restore"),
        }


def _parse(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
