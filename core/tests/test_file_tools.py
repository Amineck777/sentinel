"""ファイルの道具(ADR 0123 PR4)のテスト。

- 触ってよいフォルダの外・隠しファイル・リンクでの抜け出しを断ること
- 探す・読む・メモを作る(上書きしない)・移す・ゴミ箱(完全には消さない)
- 窓口(GET/PUT /v1/tools/files)
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.db import Store
from sentinel_core.settings import Settings
from sentinel_core.tools.base import Risk, ToolContext
from sentinel_core.tools.files import tools as ft
from sentinel_core.tools.files.roots import FileAccessError, FileRoots


@pytest.fixture()
def roots(tmp_path: Path) -> FileRoots:
    home = tmp_path / "エヴァ"
    home.mkdir()
    (home / "議事録.md").write_text("来週の会議は火曜。", encoding="utf-8")
    (home / "メモ").mkdir()
    (home / "メモ" / "買い物.txt").write_text("牛乳と卵", encoding="utf-8")
    (home / ".env").write_text("SECRET=1", encoding="utf-8")
    (home / ".hidden").mkdir()
    (home / ".hidden" / "議事録の控え.md").write_text("x", encoding="utf-8")
    (tmp_path / "外.txt").write_text("外のファイル", encoding="utf-8")
    return FileRoots(Store(tmp_path / "t.db"), default=home)


def run(tool: Any, **args: Any):
    return asyncio.run(tool.run(args, ToolContext()))


# --- 触ってよいフォルダ ---


def test_resolve_stays_inside(roots: FileRoots, tmp_path: Path):
    home = roots.default.resolve()
    assert roots.resolve("議事録.md") == home / "議事録.md"
    assert roots.resolve("「メモ/買い物.txt」") == home / "メモ" / "買い物.txt"
    for bad in ("../外.txt", str(tmp_path / "外.txt"), ".env", ".hidden/議事録の控え.md", ""):
        with pytest.raises(FileAccessError):
            roots.resolve(bad)
    with pytest.raises(FileAccessError):
        roots.resolve("無いファイル.md")
    # 新しく作るときは無くてよいが、外はだめ
    assert roots.resolve("新しい.md", must_exist=False) == home / "新しい.md"
    with pytest.raises(FileAccessError):
        roots.resolve("../新しい.md", must_exist=False)


@pytest.mark.skipif(os.name == "nt", reason="Windows ではリンクを作るのに権限が要る")
def test_symlink_cannot_escape(roots: FileRoots, tmp_path: Path):
    (roots.default / "抜け道").symlink_to(tmp_path)
    with pytest.raises(FileAccessError):
        roots.resolve("抜け道/外.txt")


def test_roots_setting(roots: FileRoots, tmp_path: Path):
    assert not roots.custom()
    other = tmp_path / "仕事"
    other.mkdir()
    roots.set_roots([str(other), str(roots.default)])
    assert roots.custom() and roots.roots() == [other.resolve(), roots.default.resolve()]
    with pytest.raises(ValueError):
        roots.set_roots([str(tmp_path / "無いフォルダ")])
    with pytest.raises(ValueError):
        roots.set_roots(["相対/パス"])


def test_default_root_is_created_on_first_use(tmp_path: Path):
    r = FileRoots(None, default=tmp_path / "ドキュメント" / "エヴァ")
    assert r.roots(create_default=False) == []
    assert r.roots() == [(tmp_path / "ドキュメント" / "エヴァ").resolve()]


# --- 道具 ---


def test_specs_risk_and_summary():
    assert ft.SEARCH_SPEC.risk == Risk.READ and ft.READ_SPEC.risk == Risk.READ
    assert ft.WRITE_SPEC.risk == Risk.WRITE and ft.MOVE_SPEC.risk == Risk.WRITE
    assert ft.TRASH_SPEC.risk == Risk.DESTRUCTIVE


def test_search_by_name_and_content_skips_hidden(roots: FileRoots):
    r = run(ft.SearchFilesTool(roots), query="議事録")
    assert r.ok and r.external
    assert [f["path"] for f in r.data["files"]] == [
        "エヴァ/議事録.md"
    ]  # 隠しフォルダの控えは出ない
    r = run(ft.SearchFilesTool(roots), query="牛乳")
    assert [(f["path"], f["found_in"]) for f in r.data["files"]] == [
        ("エヴァ/メモ/買い物.txt", "content")
    ]
    assert not run(ft.SearchFilesTool(roots), query="SECRET").data["files"]


def test_read_text_and_refuse_others(roots: FileRoots):
    r = run(ft.ReadFileTool(roots), path="議事録.md")
    assert r.ok and r.external and r.data["text"] == "来週の会議は火曜。"
    (roots.default / "絵.png").write_bytes(b"\x89PNG")
    assert not run(ft.ReadFileTool(roots), path="絵.png").ok
    big = roots.default / "大きい.txt"
    big.write_text("あ" * 5000, encoding="utf-8")
    r = run(ft.ReadFileTool(roots), path="大きい.txt")
    assert r.ok and r.data["truncated"] is False
    big.write_text("a" * (ft.READ_MAX_CHARS + 10), encoding="utf-8")
    assert run(ft.ReadFileTool(roots), path="大きい.txt").data["truncated"] is True


def test_write_note_never_overwrites(roots: FileRoots):
    r = run(ft.WriteNoteTool(roots), name="議事録", text="新しい中身")
    assert r.ok and r.data["path"] == "エヴァ/議事録 (2).md"
    assert (roots.default / "議事録.md").read_text(encoding="utf-8") == "来週の会議は火曜。"
    assert (roots.default / "議事録 (2).md").read_text(encoding="utf-8") == "新しい中身"
    assert run(ft.WriteNoteTool(roots), name="メモ/献立.txt", text="カレー").ok
    assert not run(ft.WriteNoteTool(roots), name="無いフォルダ/a.md", text="x").ok
    assert not run(ft.WriteNoteTool(roots), name="../外に作る.md", text="x").ok


def test_move_and_rename(roots: FileRoots):
    r = run(ft.MoveFileTool(roots), src="議事録.md", dest="メモ")
    assert r.ok and r.data["to"] == "エヴァ/メモ/議事録.md"
    r = run(ft.MoveFileTool(roots), src="メモ/議事録.md", dest="メモ/会議")  # 拡張子は残す
    assert r.ok and (roots.default / "メモ" / "会議.md").exists()
    # 同じ名前があれば止める・外へは移せない
    (roots.default / "メモ" / "x.md").write_text("1", encoding="utf-8")
    assert not run(ft.MoveFileTool(roots), src="メモ/会議.md", dest="メモ/x.md").ok
    assert not run(ft.MoveFileTool(roots), src="メモ/会議.md", dest="../会議.md").ok


def test_trash_uses_recycle_bin(roots: FileRoots, monkeypatch: pytest.MonkeyPatch):
    sent: list[str] = []
    monkeypatch.setattr(ft, "send2trash", lambda p: sent.append(p))
    r = run(ft.TrashFileTool(roots), path="議事録.md")
    assert r.ok and sent == [str(roots.default.resolve() / "議事録.md")]
    assert not run(ft.TrashFileTool(roots), path="メモ").ok  # フォルダは送らない
    assert not run(ft.TrashFileTool(roots), path=".env").ok


# --- 窓口 ---


class _NoLLM:
    async def stream_chat(self, messages, *, model=None):  # pragma: no cover
        yield ""

    async def is_reachable(self) -> bool:
        return False


def test_files_endpoint(tmp_path: Path):
    home = tmp_path / "既定"
    (tmp_path / "config.yaml").write_text(
        f'tools:\n  files_default_root: "{home.as_posix()}"\n', encoding="utf-8"
    )
    app = create_app(Settings.load(data_dir=tmp_path), token="t", dev=True, llm=_NoLLM())
    h = {"X-Sentinel-Token": "t"}
    other = tmp_path / "仕事"
    other.mkdir()
    with TestClient(app) as c:
        st = c.get("/v1/tools/files", headers=h).json()
        assert st == {"roots": [str(home)], "default": str(home), "custom": False}
        assert not home.exists()  # 見るだけでは作らない
        st = c.put("/v1/tools/files", headers=h, json={"roots": [str(other)]}).json()
        assert st["roots"] == [str(other.resolve())] and st["custom"] is True
        r = c.put("/v1/tools/files", headers=h, json={"roots": [str(tmp_path / "無い")]})
        assert r.status_code == 422
        st = c.put("/v1/tools/files", headers=h, json={"roots": []}).json()
        assert st["custom"] is False
    ids = {s.id for s in app.state.tools.specs()}
    assert {"files.search_files", "files.trash_file", "files.write_note"} <= ids


def test_append_note(roots: FileRoots):
    tool = ft.AppendNoteTool(roots)
    home = roots.default.resolve()
    r = run(tool, path="議事録", text="helloworld")  # 拡張子を省いても .md を探す
    assert r.ok and r.data["full_path"] == str(home / "議事録.md")
    assert (home / "議事録.md").read_text(encoding="utf-8") == "来週の会議は火曜。\nhelloworld"
    run(tool, path="議事録.md", text="二行目\n")
    run(tool, path="議事録.md", text="三行目")
    assert (home / "議事録.md").read_text(encoding="utf-8").endswith("helloworld\n二行目\n三行目")
    assert not run(tool, path="議事録.md", text=" ").ok
    assert not run(tool, path="../外.txt", text="x").ok
    assert not run(tool, path=".env", text="x").ok
    assert tool.spec.risk == Risk.WRITE


def test_results_carry_full_path(roots: FileRoots):
    home = roots.default.resolve()
    r = run(ft.WriteNoteTool(roots), name="テスト", text="")
    assert r.ok and r.data["full_path"] == str(home / "テスト.md")
    hits = run(ft.SearchFilesTool(roots), query="テスト").data["files"]
    assert hits[0]["full_path"] == str(home / "テスト.md")


def test_folder_names_at_the_head_are_dropped(roots: FileRoots):
    """「ドキュメントに作って」で振り分け役が付けがちな「ドキュメント/」「エヴァ/」は外す(実機)。"""
    home = roots.default.resolve()
    for name in ("ドキュメント/テスト.txt", "Documents/テスト2.txt", "エヴァ/テスト3.txt"):
        r = run(ft.WriteNoteTool(roots), name=name, text="helloworld")
        assert r.ok, (name, r.error)
        assert Path(r.data["full_path"]).parent == home
    # 中のフォルダ名はそのまま(メモ/買い物.txt)
    assert roots.resolve("エヴァ/メモ/買い物.txt") == home / "メモ" / "買い物.txt"
