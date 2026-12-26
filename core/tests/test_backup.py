"""記憶のバックアップ(backup/。ADR 0131)のテスト。

- 取る: 書き込みの最中でもそろった中身・途中で失敗しても前の分が残る・残す数
- 戻す: 予約 → 次の起動で入れ替え・取り消し・途中で止まっても続きから・壊れた ZIP は断る
- 完全に削除した記憶が、戻しても生き返らない
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sqlite3
import sys
import threading
import zipfile
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.backup import (
    BackupConfig,
    BackupError,
    BackupService,
    apply_pending,
    restore,
    vault,
)
from sentinel_core.backup import archive as archive_mod
from sentinel_core.backup import service as service_mod
from sentinel_core.backup.keep import to_keep
from sentinel_core.db import SCHEMA_VERSION, Store
from sentinel_core.memory.graph import MemoryGraph
from sentinel_core.memory.longterm import Extraction, LongTermStore, NewFact
from sentinel_core.settings import Settings

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}


class Env:
    """データの場所と置き場所ひとそろい。"""

    def __init__(self, tmp: Path) -> None:
        self.data = tmp / "sentinel"
        (self.data / "data").mkdir(parents=True)
        self.db = self.data / "data" / "sentinel.db"
        self.out = tmp / "バックアップ"
        self.now = datetime(2026, 12, 26, 3, 0, tzinfo=UTC)
        self.busy = False
        self.open()
        self.service.update({"dir": str(self.out)})

    def open(self) -> None:
        """アプリの起動にあたる(予約があれば入れ替えてから DB を開く)。"""
        self.applied = apply_pending(self.data, self.db)
        self.store = Store(self.db)
        self.service = BackupService(
            self.store,
            BackupConfig(),
            data_dir=self.data,
            training_dir=lambda: self.data / "training",
            is_busy=lambda: self.busy,
            clock=lambda: self.now,
        )

    def say(self, text: str) -> str:
        sid = self.store.ensure_session("s", "eva")
        return self.store.add_message(sid, "user", text, character_id="eva")

    def learn(self, fact: str) -> str:
        """話したことから事実を1つ覚える。戻り値は記憶の ID。"""
        self.say(f"原文: {fact}")
        lt = LongTermStore(self.db)
        pending = lt.pending_messages("s")
        ids = [m.id for m in pending]
        lt.save_extraction(
            session_id="s",
            character_id="eva",
            messages=pending,
            result=Extraction(
                episode=None,
                facts=[NewFact("preference", fact, "fact", 0.8, 0.5, None, ids)],
                corrections=[],
                entities=[],
            ),
            model="eva",
            started_at="2026-12-26T01:00:00Z",
            duration_ms=1,
        )
        with closing(sqlite3.connect(self.db)) as c:
            row = c.execute("SELECT id FROM facts WHERE content=?", (fact,)).fetchone()
        return str(row[0])

    def texts(self) -> list[str]:
        with closing(sqlite3.connect(self.db)) as c:
            return [r[0] for r in c.execute("SELECT content FROM messages ORDER BY rowid")]

    def facts(self) -> list[str]:
        with closing(sqlite3.connect(self.db)) as c:
            return [r[0] for r in c.execute("SELECT content FROM facts ORDER BY rowid")]

    def take(self) -> dict[str, Any]:
        return asyncio.run(self.service.run())

    def zips(self) -> list[str]:
        return sorted(p.name for p in self.out.iterdir())

    def go_back(self, name: str) -> None:
        asyncio.run(self.service.schedule(name))
        self.open()


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


# --- 残す数 ---


def test_keep_daily_weekly_monthly():
    # 1日2回、400日分。日ごと7・週ごと4・月ごと12 の、重なりを除いた数だけ残る
    start = datetime(2026, 12, 26, 20, 0)
    times = [start - timedelta(days=d, hours=h) for d in range(400) for h in (0, 12)]
    kept = sorted(to_keep(times, 7, 4, 12), reverse=True)
    # 直近の24時間は全部、その前は1日に1つ(その日の新しい方)
    assert kept[1] == start - timedelta(hours=12)
    assert [kept[0], *kept[2:8]] == [start - timedelta(days=d) for d in range(7)]
    assert len({(t.year, t.month) for t in kept}) == 12
    assert len(kept) <= 1 + 7 + 4 + 12
    # 毎日取って毎日片付けても、1年前の月の分まで残る(月の最後の1つが残り続ける)
    have: set[datetime] = set()
    for t in sorted(times):
        have = to_keep(have | {t}, 7, 4, 12)
    assert have == set(kept)


def test_keep_always_leaves_newest():
    t = datetime(2026, 1, 1)
    assert to_keep([t, t - timedelta(days=1)], 0, 0, 0) == {t}


# --- 取る ---


def test_backup_contains_memory_persona_and_settings(env: Env, tmp_path: Path):
    env.say("こんにちは")
    (env.data / "config.yaml").write_text("llm: {}\n", encoding="utf-8")
    (env.data / "characters" / "eva").mkdir(parents=True)
    (env.data / "characters" / "eva" / "character.yaml").write_text("id: eva\n", encoding="utf-8")
    persona = tmp_path / "persona_private"
    (persona / ".git").mkdir(parents=True)
    (persona / ".git" / "HEAD").write_text("x", encoding="utf-8")
    (persona / "仕様.md").write_text("メイド", encoding="utf-8")
    env.service.update({"extra_dirs": [str(persona)]})
    got = env.take()
    assert got["counts"]["messages"] == 1 and got["warnings"] == []
    with zipfile.ZipFile(env.out / got["name"]) as z:
        names = set(z.namelist())
        assert z.read("extra/0/仕様.md").decode() == "メイド"
    assert {"db/sentinel.db", "data/config.yaml", "data/characters/eva/character.yaml"} <= names
    assert not any(".git" in n for n in names)
    assert not (env.data / "backup_work").exists()


def test_backup_while_writing_is_consistent(env: Env):
    stop = threading.Event()

    def writer() -> None:
        while not stop.is_set():
            env.say("書いている最中")

    t = threading.Thread(target=writer)
    t.start()
    try:
        got = env.take()
    finally:
        stop.set()
        t.join()
    env.go_back(got["name"])
    assert len(env.texts()) == got["counts"]["messages"]


def test_failed_backup_keeps_previous(env: Env, monkeypatch: pytest.MonkeyPatch):
    env.take()
    before = env.zips()

    def broken(*_: Any) -> None:
        raise BackupError("確かめたら壊れていた")

    monkeypatch.setattr(archive_mod, "verify", broken)
    with pytest.raises(BackupError):
        env.take()
    assert env.zips() == before  # 書きかけも残らない
    info = env.service.to_json()
    assert info["last"]["error"] == "確かめたら壊れていた"
    assert info["last_ok"] is not None


def test_no_space(env: Env, monkeypatch: pytest.MonkeyPatch):
    class Usage:
        free = 10

    monkeypatch.setattr(archive_mod.shutil, "disk_usage", lambda _: Usage)
    with pytest.raises(BackupError, match="空き"):
        env.take()


def test_big_or_missing_folder_is_left_out_with_warning(env: Env, tmp_path: Path):
    big = tmp_path / "大きい"
    big.mkdir()
    (big / "a.bin").write_bytes(b"0" * 2000)
    env.service.update({"extra_dirs": [str(big), str(tmp_path / "無い")]})
    env.service._cfg = BackupConfig(extra_max_mb=0.001)
    got = env.take()
    assert len(got["warnings"]) == 2
    with zipfile.ZipFile(env.out / got["name"]) as z:
        assert not any(n.startswith("extra/") for n in z.namelist())


def test_other_files_and_other_memory_are_never_removed(env: Env):
    env.out.mkdir()
    other = "eva-00000000-20200101-000000.zip"  # 別の記憶データの分
    (env.out / other).write_bytes(b"x")
    (env.out / "大事なメモ.txt").write_text("x", encoding="utf-8")
    env.service._cfg = BackupConfig(keep_daily=1, keep_weekly=0, keep_monthly=0)
    old = env.take()["name"]
    aged = old.replace(old[13:21], "20250101")  # 1年以上前に取ったことにする
    (env.out / old).rename(env.out / aged)
    env.take()
    names = env.zips()
    assert aged not in names
    assert other in names and "大事なメモ.txt" in names
    assert len(names) == 3


def test_folder_rules(env: Env):
    with pytest.raises(ValueError, match="中には置けません"):
        env.service.update({"dir": str(env.data / "x")})
    with pytest.raises(ValueError, match="フルパス"):
        env.service.update({"dir": "x"})
    with pytest.raises(ValueError, match="記憶の本体"):
        env.service.update({"extra_dirs": [str(env.data.parent)]})


# --- いつ取るか ---


def test_due(env: Env):
    assert not env.service.due()  # 起動した直後
    env.now += timedelta(minutes=11)
    assert env.service.due()
    env.busy = True
    assert not env.service.due()
    env.busy = False
    env.take()
    assert not env.service.due()
    env.now += timedelta(hours=20)
    assert env.service.due()
    env.service.update({"auto": False})
    assert not env.service.due()


def test_not_due_until_folder_is_chosen(env: Env):
    env.service.update({"dir": ""})
    env.now += timedelta(days=10)
    assert not env.service.due() and not env.service.overdue()


def test_changed_folder_is_due_at_once(env: Env, tmp_path: Path):
    env.now += timedelta(hours=1)
    env.take()
    env.service.update({"dir": str(tmp_path / "別の場所")})
    assert env.service.due()


def test_auto_failure_waits_and_overdue(env: Env, monkeypatch: pytest.MonkeyPatch):
    env.now += timedelta(minutes=11)

    def fail(*_: Any) -> None:
        raise OSError("ドライブが無い")

    monkeypatch.setattr(service_mod.archive, "write", fail)
    asyncio.run(env.service._auto())
    assert not env.service.due()  # 1時間は試さない
    env.now += timedelta(hours=1)
    assert env.service.due()
    assert not env.service.overdue()
    env.now += timedelta(days=3)
    assert env.service.overdue()


def test_after_reflection(env: Env):
    asyncio.run(env.service.after_reflection())
    assert len(env.zips()) == 1
    asyncio.run(env.service.after_reflection())  # 取ったばかりなら取らない
    assert len(env.zips()) == 1


# --- 戻す ---


def test_restore_and_undo(env: Env):
    env.say("前の話")
    name = env.take()["name"]
    env.say("あとの話")
    env.go_back(name)
    assert env.applied and env.texts() == ["前の話"]
    info = env.service.to_json()
    assert info["last_restore"]["ok"] and info["can_undo"] and info["pending"] is None
    assert info["dir"] == str(env.out)  # 置き場所の設定は今のまま
    assert info["last_ok"]["at"]
    asyncio.run(env.service.schedule_undo())
    env.open()
    assert env.texts() == ["前の話", "あとの話"]


def test_cancel(env: Env):
    env.say("前の話")
    name = env.take()["name"]
    env.say("あとの話")
    asyncio.run(env.service.schedule(name))
    assert env.service.to_json()["pending"]["name"] == name
    asyncio.run(env.service.cancel_restore())
    env.open()
    assert not env.applied and len(env.texts()) == 2


def test_broken_or_unknown_zip_is_refused(env: Env):
    name = env.take()["name"]
    path = env.out / name
    data = bytearray(path.read_bytes())
    data[200] ^= 0xFF
    path.write_bytes(bytes(data))
    with pytest.raises(BackupError):
        asyncio.run(env.service.schedule(name))
    with pytest.raises(BackupError, match="見つかりません"):
        asyncio.run(env.service.schedule("../x.zip"))
    env.open()
    assert not env.applied


def test_newer_schema_is_refused(env: Env, monkeypatch: pytest.MonkeyPatch):
    name = env.take()["name"]
    monkeypatch.setattr(restore, "SCHEMA_VERSION", SCHEMA_VERSION - 1)
    with pytest.raises(BackupError, match="新しい版"):
        asyncio.run(env.service.schedule(name))


@pytest.mark.parametrize("stop_at", ["replace", "carry"])
def test_power_loss_during_swap_continues(env: Env, monkeypatch: pytest.MonkeyPatch, stop_at: str):
    """入れ替えの前後どちらで止まっても、次の起動で終わり、元の記憶も残る。"""
    env.say("前の話")
    name = env.take()["name"]
    env.say("あとの話")
    asyncio.run(env.service.schedule(name))

    class PowerOff(BaseException):
        pass

    def off(*_: Any, **__: Any) -> None:
        raise PowerOff

    with monkeypatch.context() as m:
        if stop_at == "replace":
            real = restore.os.replace

            def replace(src: Any, dest: Any) -> None:
                if Path(dest) == env.db:
                    raise PowerOff
                real(src, dest)

            m.setattr(restore.os, "replace", replace)
        else:
            m.setattr(restore, "_carry_over", off)
        with pytest.raises(PowerOff):
            env.open()
    env.open()
    assert env.applied and env.texts() == ["前の話"]
    asyncio.run(env.service.schedule_undo())
    env.open()
    assert env.texts() == ["前の話", "あとの話"]


def test_failure_after_swap_puts_memory_back(env: Env, monkeypatch: pytest.MonkeyPatch):
    env.say("前の話")
    name = env.take()["name"]
    env.say("あとの話")
    asyncio.run(env.service.schedule(name))

    def fail(*_: Any) -> None:
        raise RuntimeError("移行に失敗")

    with monkeypatch.context() as m:
        m.setattr(restore, "_carry_over", fail)
        env.open()
    assert not env.applied and env.texts() == ["前の話", "あとの話"]
    got = env.service.to_json()["last_restore"]
    assert not got["ok"] and "移行に失敗" in got["error"]


def test_restore_over_broken_db(env: Env):
    env.say("前の話")
    name = env.take()["name"]
    asyncio.run(env.service.schedule(name))
    for suffix in ("-wal", "-shm"):
        env.db.with_name(env.db.name + suffix).unlink(missing_ok=True)
    env.db.write_bytes(b"broken" * 1000)
    env.open()
    assert env.texts() == ["前の話"]
    assert env.db.with_name("sentinel.db.broken").exists()


# --- 完全に削除した記憶 ---


def test_purged_memory_does_not_come_back(env: Env):
    env.learn("紅茶が好き")
    secret = env.learn("消したい話")
    name = env.take()["name"]
    MemoryGraph(env.db).purge("fact", secret)
    env.go_back(name)
    assert env.facts() == ["紅茶が好き"]
    assert not any("消したい話" in t for t in env.texts())
    assert "消したい話".encode() not in env.db.read_bytes()


def test_purged_raw_message_does_not_come_back(env: Env):
    """記憶になる前の原文だけが入っているバックアップでも、消した原文は生き返らない。"""
    env.say("原文: 消したい話")
    name = env.take()["name"]
    secret = env.learn("消したい話")
    MemoryGraph(env.db).purge("fact", secret)
    env.go_back(name)
    assert env.texts() == []
    # 印も引き継ぐので、もう一度同じ日に戻しても出てこない
    env.go_back(name)
    assert env.texts() == []


def test_marks_come_from_newest_backup_when_db_is_lost(env: Env):
    secret = env.learn("消したい話")
    old = env.take()["name"]
    MemoryGraph(env.db).purge("fact", secret)
    env.take()
    asyncio.run(env.service.schedule(old))
    for p in env.db.parent.glob("sentinel.db*"):
        p.unlink()
    env.open()
    assert env.facts() == [] and env.texts() == []


def test_after_purge_drops_old_copies(env: Env):
    env.say("前の話")
    first = env.take()["name"]
    env.go_back(first)
    (env.db.parent / "sentinel.db.bak-v20").write_bytes(b"x")
    got = asyncio.run(env.service.after_purge())
    assert got["removed"] == 3  # 古い ZIP・戻す前の記憶・版を上げる前の写し
    assert len(env.zips()) == 1 and env.zips() != [first]
    assert not env.service.to_json()["can_undo"]


def test_after_purge_removes_nothing_when_new_backup_fails(
    env: Env, monkeypatch: pytest.MonkeyPatch
):
    env.take()
    monkeypatch.setattr(
        archive_mod, "verify", lambda *_: (_ for _ in ()).throw(BackupError("だめ"))
    )
    with pytest.raises(BackupError):
        asyncio.run(env.service.after_purge())
    assert len(env.zips()) == 1


def test_failed_restore_never_brings_back_an_older_before(
    env: Env, monkeypatch: pytest.MonkeyPatch
):
    """今の DB が壊れていて写せなかったときは、前に戻した回の古い before-restore を使わない。"""
    env.say("古い話")
    first = env.take()["name"]
    env.go_back(first)  # ここで before-restore ができる
    env.say("新しい話")
    second = env.take()["name"]
    asyncio.run(env.service.schedule(second))
    env.db.write_bytes(b"broken" * 1000)
    monkeypatch.setattr(restore, "_carry_over", lambda *_: (_ for _ in ()).throw(OSError("だめ")))
    env.open()
    assert not env.applied
    assert env.texts() == ["古い話", "新しい話"]  # 選んだ日の記憶のまま開く
    assert env.db.with_name("sentinel.db.broken").exists()


# --- ZIP の中の名前 ---


@pytest.mark.parametrize("name", ["../x", "/etc/x", "a/../../x", "C:/x", "a\\x"])
def test_unsafe_entry_names(name: str):
    with pytest.raises(ValueError):
        archive_mod.safe_entry(name)


# --- 窓口とスクリプト ---


def _app(data: Path) -> TestClient:
    return TestClient(create_app(settings=Settings.load(data), token=TOKEN))


def test_api_roundtrip(tmp_path: Path):
    data, out = tmp_path / "d", tmp_path / "out"
    with _app(data) as c:
        assert c.get("/v1/backup").status_code == 401
        assert c.get("/v1/backup", headers=H).json()["dir"] is None
        assert c.post("/v1/backup", headers=H).status_code == 409
        r = c.patch("/v1/backup/settings", headers=H, json={"dir": str(out)})
        assert r.json()["dir"] == str(out)
        c.app.state.store.add_message(  # type: ignore[attr-defined]
            c.app.state.store.ensure_session("s", None),  # type: ignore[attr-defined]
            "user",
            "前の話",
        )
        name = c.post("/v1/backup", headers=H).json()["name"]
        c.app.state.store.add_message("s", "user", "あとの話")  # type: ignore[attr-defined]
        items = c.get("/v1/backup/list", headers=H).json()["items"]
        assert [i["name"] for i in items] == [name] and items[0]["counts"]["messages"] == 1
        assert c.post("/v1/backup/restore", headers=H, json={"name": "x"}).status_code == 409
        r = c.post("/v1/backup/restore", headers=H, json={"name": name})
        assert r.json()["pending"]["name"] == name
    with _app(data) as c:
        got = c.get("/v1/backup", headers=H).json()
        assert got["last_restore"]["ok"] and got["counts"]["messages"] == 1


def _script() -> Any:
    path = Path(__file__).parents[2] / "scripts" / "restore_backup.py"
    spec = importlib.util.spec_from_file_location("restore_backup", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_restore_script_on_new_pc(env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    env.say("前の話")
    (env.data / "characters" / "eva").mkdir(parents=True)
    (env.data / "characters" / "eva" / "character.yaml").write_text("id: eva\n", encoding="utf-8")
    persona = tmp_path / "persona_private"
    persona.mkdir()
    (persona / "仕様.md").write_text("バックアップの中身", encoding="utf-8")
    env.service.update({"extra_dirs": [str(persona)]})
    name = env.take()["name"]
    (persona / "仕様.md").write_text("手元で直した", encoding="utf-8")

    new = tmp_path / "新しいPC"
    monkeypatch.setenv("SENTINEL_DATA_DIR", str(new))
    mod = _script()
    monkeypatch.setattr(mod, "core_is_running", lambda: False)
    monkeypatch.setattr(mod, "shell_settings_path", lambda: tmp_path / "shell" / "s.json")
    monkeypatch.setattr(sys, "argv", ["x", str(env.out / name), "--yes"])
    assert mod.main() == 0
    with closing(sqlite3.connect(new / "data" / "sentinel.db")) as c:
        assert [r[0] for r in c.execute("SELECT content FROM messages")] == ["前の話"]
    assert (new / "characters" / "eva" / "character.yaml").exists()
    # 手元で直したフォルダは上書きせず、隣に置く
    assert (persona / "仕様.md").read_text(encoding="utf-8") == "手元で直した"
    beside = next(tmp_path.glob("persona_private.restored-*"))
    assert (beside / "仕様.md").read_text(encoding="utf-8") == "バックアップの中身"


def test_manifest_is_readable_json(env: Env):
    name = env.take()["name"]
    with zipfile.ZipFile(env.out / name) as z:
        got = json.loads(z.read("manifest.json"))
    assert got["counts"]["schema"] == SCHEMA_VERSION


# --- PC の外への暗号化コピー(ADR 0132) ---

PASS = "すいかと銀のほうき 42"


@pytest.fixture
def secrets(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """資格情報マネージャーの代わり(テストで本物に触らない)。"""
    kept: dict[str, str] = {}

    def put(name: str, value: str | None) -> None:
        kept.pop(name, None)
        if value:
            kept[name] = value

    monkeypatch.setattr(service_mod, "get_secret", kept.get)
    monkeypatch.setattr(service_mod, "set_secret", put)
    return kept


@pytest.fixture
def away(env: Env, tmp_path: Path, secrets: dict[str, str]) -> Path:
    """外へのコピーをオンにした状態。戻り値は外の置き場所。"""
    folder = tmp_path / "OneDrive"
    folder.mkdir()
    env.service.set_passphrase(PASS)
    env.service.update({"offsite_dir": str(folder), "offsite": True})
    return folder


@pytest.mark.parametrize("size", [0, 5, 1024 * 1024, 2 * 1024 * 1024 + 3])
def test_vault_roundtrip(tmp_path: Path, size: int):
    src, box, back = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    src.write_bytes(b"\x07" * size)
    vault.encrypt(src, box, PASS)
    vault.decrypt(box, back, f"  {PASS.replace('42', '４２')} ")  # 全角でも空白つきでも同じ
    assert back.read_bytes() == src.read_bytes()


def test_vault_refuses_tampering(tmp_path: Path):
    src, box, back = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    src.write_bytes(bytes(3 * 1024 * 1024))
    vault.encrypt(src, box, PASS)
    good = box.read_bytes()
    head, part = 31, 1024 * 1024 + 16  # 先頭の決まった部分と、かたまり1つの大きさ
    one, two, three = (good[head + i * part : head + (i + 1) * part] for i in range(3))
    bad = {
        "1ビット違う": good[:-1] + bytes([good[-1] ^ 1]),
        "最後を切り落とす": good[:head] + one + two,
        "順番を入れ替える": good[:head] + two + one + three,
        "別のファイル": b"PK" + good,
    }
    for why, data in bad.items():
        box.write_bytes(data)
        with pytest.raises(BackupError):
            vault.decrypt(box, back, PASS)
        assert not back.exists(), why  # 途中までの中身を残さない
    box.write_bytes(good)
    with pytest.raises(BackupError, match="合言葉"):
        vault.decrypt(box, back, "ちがう合言葉ちがう合言葉")


def test_offsite_is_off_until_ready(env: Env, tmp_path: Path, secrets: dict[str, str]):
    folder = tmp_path / "usb"
    folder.mkdir()
    env.take()
    assert list(folder.iterdir()) == []
    with pytest.raises(ValueError, match="置き場所"):
        env.service.update({"offsite": True})
    with pytest.raises(ValueError, match="合言葉"):
        env.service.update({"offsite_dir": str(folder), "offsite": True})
    with pytest.raises(ValueError, match="12文字"):
        env.service.set_passphrase("短い")
    assert not env.service.settings.offsite() and not secrets


def test_offsite_weekly_keeps_one(env: Env, away: Path, tmp_path: Path):
    env.say("ひみつの話")
    env.take()
    first = [p.name for p in away.iterdir()]
    assert len(first) == 1 and "ひみつ".encode() not in (away / first[0]).read_bytes()
    env.now += timedelta(days=6)
    env.take()
    assert [p.name for p in away.iterdir()] == first  # まだ7日たっていない
    env.now += timedelta(days=1)
    name = env.take()["name"]
    assert [p.stem for p in away.iterdir()] == [Path(name).stem]  # 置き直して、前の分は消す
    # 開くと、手元の ZIP と同じもの
    back = tmp_path / "back.zip"
    vault.decrypt(next(away.iterdir()), back, PASS)
    assert back.read_bytes() == (env.out / name).read_bytes()


def test_offsite_failure_keeps_local_backup(env: Env, away: Path):
    away.rmdir()  # USB メモリを抜いた
    assert env.take()["name"] in env.zips()
    info = env.service.to_json()
    assert (
        info["last"].get("error") is None and "見つかりません" in info["offsite"]["last"]["error"]
    )
    assert not away.exists()  # 勝手にフォルダを作らない
    assert not info["offsite"]["overdue"]
    env.now += timedelta(days=4)
    assert env.service.to_json()["offsite"]["overdue"]
    with pytest.raises(BackupError, match="見つかりません"):
        asyncio.run(env.service.run_offsite())


def test_new_passphrase_replaces_copy(env: Env, away: Path, tmp_path: Path):
    env.take()
    env.service.set_passphrase("あたらしい合言葉はこちら")
    env.take()  # 7日たっていなくても置き直す
    (only,) = away.iterdir()
    vault.decrypt(only, tmp_path / "x.zip", "あたらしい合言葉はこちら")
    env.service.set_passphrase(None)
    assert not env.service.settings.offsite()  # 合言葉が無ければ止まる


def test_purge_also_cleans_offsite(env: Env, away: Path):
    env.take()
    before = {p.name for p in away.iterdir()}
    got = asyncio.run(env.service.after_purge())
    assert "offsite_error" not in got
    assert len(list(away.iterdir())) == 1 and before.isdisjoint(p.name for p in away.iterdir())
    # 止めたあとに残っていたコピーも消す
    env.service.update({"offsite": False})
    asyncio.run(env.service.after_purge())
    assert list(away.iterdir()) == []
    # 外の置き場所に届かないときは、黙って済ませず知らせる
    away.rmdir()
    assert "見つかりません" in asyncio.run(env.service.after_purge())["offsite_error"]


def test_restore_script_opens_offsite_copy(
    env: Env, away: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    env.say("前の話")
    env.take()
    (copy,) = away.iterdir()
    new = tmp_path / "新しいPC"
    monkeypatch.setenv("SENTINEL_DATA_DIR", str(new))
    mod = _script()
    monkeypatch.setattr(mod, "core_is_running", lambda: False)
    monkeypatch.setattr(sys, "argv", ["x", str(copy), "--yes"])
    monkeypatch.setattr(mod.getpass, "getpass", lambda *_: "まちがえた合言葉です")
    assert mod.main() == 1 and not new.exists()
    monkeypatch.setattr(mod.getpass, "getpass", lambda *_: PASS)
    assert mod.main() == 0
    with closing(sqlite3.connect(new / "data" / "sentinel.db")) as c:
        assert [r[0] for r in c.execute("SELECT content FROM messages")] == ["前の話"]


def test_passphrase_api_never_returns_it(tmp_path: Path, secrets: dict[str, str]):
    with _app(tmp_path / "d") as c:
        r = c.post("/v1/backup/passphrase", headers=H, json={"passphrase": "短い"})
        assert r.status_code == 422
        r = c.post("/v1/backup/passphrase", headers=H, json={"passphrase": PASS})
        assert r.json()["offsite"]["has_passphrase"] and "すいか" not in r.text
        assert c.post("/v1/backup/offsite", headers=H).status_code == 409
