"""ファイルの道具(ADR 0123 PR4)。どれも「触ってよいフォルダ」(roots.py)の中だけで動く。

| 道具 | 危険度 | 承認の既定 |
| files.search_files | read | 要らない |
| files.read_file | read | 要らない(中身は外部の文として扱い、汚れの印を付ける) |
| files.write_note | write | 毎回聞く。上書きしない(同じ名前なら「(2)」を付ける) |
| files.append_note | write | 毎回聞く。文字のファイルの末尾に書き足す(前の中身は消さない) |
| files.move_file | write | 毎回聞く。移動先に同じ名前があれば止める |
| files.trash_file | destructive | 毎回聞く(下げられない)。ゴミ箱へ送るだけで、完全には消さない |

重い処理(フォルダを歩く・PDF を読む)は asyncio.to_thread で別スレッドに逃がし、会話を止めない。
"""

from __future__ import annotations

import asyncio
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from send2trash import send2trash  # type: ignore[import-untyped]

from sentinel_core.tools.base import ApprovalLevel, Risk, ToolContext, ToolResult, ToolSpec
from sentinel_core.tools.files.roots import FileAccessError, FileRoots, is_hidden

# 中身を読める・探せる文字のファイル
TEXT_SUFFIXES = frozenset(
    {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".yaml", ".yml", ".log", ".ini", ".toml"}
)
READ_MAX_BYTES = 2_000_000  # 読むファイルの大きさの上限(2MB)
READ_MAX_CHARS = 8000  # 返事の材料に渡す本文の上限
SEARCH_MAX_RESULTS = 20
SEARCH_MAX_FILES = 5000  # 1回の検索で見るファイルの数の上限(大きなフォルダで固まらないように)
SEARCH_CONTENT_MAX_BYTES = 1_000_000  # 中身まで探すファイルの大きさの上限
NOTE_MAX_CHARS = 20_000

SEARCH_SPEC = ToolSpec(
    id="files.search_files",
    description="触ってよいフォルダの中で、名前か中身に言葉を含むファイルを探す",
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "探す言葉(ファイル名の一部や中身の言葉)"}
        },
        "required": ["query"],
    },
    summary="『{query}』を含むファイルを探します",
)
READ_SPEC = ToolSpec(
    id="files.read_file",
    description="テキスト・Markdown・PDF のファイルを読む",
    parameters={
        "type": "object",
        "properties": {"path": {"type": "string", "description": "ファイルの名前かパス"}},
        "required": ["path"],
    },
    summary="『{path}』を読みます",
)
WRITE_SPEC = ToolSpec(
    id="files.write_note",
    description="新しいメモ(テキストファイル)を作る。同じ名前があれば別の名前にし、上書きしない",
    parameters={
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "ファイル名(拡張子が無ければ .md)",
                "maxLength": 120,
            },
            "text": {"type": "string", "description": "メモの中身"},
        },
        "required": ["name", "text"],
    },
    risk=Risk.WRITE,
    approval=ApprovalLevel.ALWAYS,
    summary="『{name}』というメモを作ります",
)
APPEND_SPEC = ToolSpec(
    id="files.append_note",
    description=(
        "あるテキストファイルの末尾に文を書き足す(前の中身は消さない)。"
        "作ったばかりのメモに「〜って書いて」と頼まれたときもこれ"
    ),
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "書き足すファイルの名前かパス"},
            "text": {"type": "string", "description": "書き足す文"},
        },
        "required": ["path", "text"],
    },
    risk=Risk.WRITE,
    approval=ApprovalLevel.ALWAYS,
    summary="『{path}』に書き足します",
)
MOVE_SPEC = ToolSpec(
    id="files.move_file",
    description="ファイルを移す・名前を変える(触ってよいフォルダの中だけ)",
    parameters={
        "type": "object",
        "properties": {
            "src": {"type": "string", "description": "移すファイル"},
            "dest": {"type": "string", "description": "移す先のフォルダか、新しい名前"},
        },
        "required": ["src", "dest"],
    },
    risk=Risk.WRITE,
    approval=ApprovalLevel.ALWAYS,
    summary="『{src}』を『{dest}』へ移します",
)
TRASH_SPEC = ToolSpec(
    id="files.trash_file",
    description="ファイルをゴミ箱へ移す(完全には消さない)",
    parameters={
        "type": "object",
        "properties": {"path": {"type": "string", "description": "ゴミ箱へ移すファイル"}},
        "required": ["path"],
    },
    risk=Risk.DESTRUCTIVE,
    approval=ApprovalLevel.ALWAYS,
    summary="『{path}』をゴミ箱へ移します",
)


def _fail(e: Exception) -> ToolResult:
    """道具の失敗。触ってよいフォルダの外などの説明は、そのままエヴァへ渡す。"""
    msg = str(e) if isinstance(e, (FileAccessError, ValueError)) else type(e).__name__
    return ToolResult(ok=False, error=msg, summary={"error": msg})


def _when(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


class _FileTool:
    """ファイルの道具の共通部分(spec と roots を持つ)。"""

    SPEC: ToolSpec

    def __init__(self, roots: FileRoots) -> None:
        self._roots = roots

    @property
    def spec(self) -> ToolSpec:
        return self.SPEC

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        raise NotImplementedError


class SearchFilesTool(_FileTool):
    SPEC = SEARCH_SPEC

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        query = str(args.get("query") or "").strip()
        if not query:
            return _fail(FileAccessError("探す言葉が分かりません"))
        try:
            hits = await asyncio.to_thread(self._search, query.lower())
        except Exception as e:
            return _fail(e)
        # ファイル名は誰でも付けられるので、外部の文として扱う(汚れの印)
        return ToolResult(
            ok=True,
            data={"query": query, "files": hits, "count": len(hits)},
            summary={"query": query, "count": len(hits)},
            external=True,
        )

    def _search(self, q: str) -> list[dict[str, Any]]:
        hits: list[dict[str, Any]] = []
        seen = 0
        for root in self._roots.roots():
            for dirpath, dirnames, filenames in os.walk(root):
                base = Path(dirpath)
                # 隠しフォルダには入らない
                dirnames[:] = [d for d in dirnames if not is_hidden(base / d)]
                for name in filenames:
                    seen += 1
                    if seen > SEARCH_MAX_FILES or len(hits) >= SEARCH_MAX_RESULTS:
                        return hits
                    path = base / name
                    if is_hidden(path):
                        continue
                    where = "name" if q in name.lower() else self._in_content(path, q)
                    if where:
                        st = path.stat()
                        hits.append(
                            {
                                "path": self._roots.display(path),
                                # 「どこにある?」に答えられるよう、PC の上の場所もそのまま渡す
                                "full_path": str(path),
                                "found_in": where,
                                "size": st.st_size,
                                "modified": _when(st.st_mtime),
                            }
                        )
        return hits

    @staticmethod
    def _in_content(path: Path, q: str) -> str | None:
        if path.suffix.lower() not in TEXT_SUFFIXES:
            return None
        try:
            if path.stat().st_size > SEARCH_CONTENT_MAX_BYTES:
                return None
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return None
        return "content" if q in text.lower() else None


class ReadFileTool(_FileTool):
    SPEC = READ_SPEC

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        try:
            path = self._roots.resolve(str(args.get("path") or ""))
            text, truncated = await asyncio.to_thread(self._read, path)
        except Exception as e:
            return _fail(e)
        shown = self._roots.display(path)
        return ToolResult(
            ok=True,
            data={"path": shown, "full_path": str(path), "text": text, "truncated": truncated},
            summary={"path": shown, "chars": len(text), "truncated": truncated},
            external=True,  # 中身は外部の文。このターンの書き込みは必ず承認制になる
        )

    @staticmethod
    def _read(path: Path) -> tuple[str, bool]:
        if not path.is_file():
            raise FileAccessError(f"『{path.name}』はファイルではありません")
        if path.stat().st_size > READ_MAX_BYTES:
            raise FileAccessError(f"『{path.name}』は大きすぎて読めません(2MB まで)")
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            from pypdf import PdfReader  # PDF を読むときだけ読み込む(起動を軽くする)

            reader = PdfReader(str(path))
            text = "\n".join((page.extract_text() or "") for page in reader.pages[:50])
        elif suffix in TEXT_SUFFIXES:
            text = path.read_text(encoding="utf-8", errors="replace")
        else:
            raise FileAccessError(f"『{path.name}』は読めない種類のファイルです")
        text = text.strip()
        if len(text) > READ_MAX_CHARS:
            return text[:READ_MAX_CHARS], True
        return text, False


class WriteNoteTool(_FileTool):
    SPEC = WRITE_SPEC

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        name = str(args.get("name") or "").strip()
        text = str(args.get("text") or "")
        try:
            if not name:
                raise FileAccessError("メモの名前が分かりません")
            if len(text) > NOTE_MAX_CHARS:
                raise FileAccessError("メモが長すぎます")
            if not Path(name).suffix:
                name += ".md"
            target = self._roots.resolve(name, must_exist=False)
            if not target.parent.is_dir():
                raise FileAccessError(f"『{Path(name).parent}』というフォルダがありません")
            target = _free_name(target)
            await asyncio.to_thread(_write_new, target, text)
        except Exception as e:
            return _fail(e)
        shown = self._roots.display(target)
        return ToolResult(
            ok=True,
            data={"path": shown, "full_path": str(target), "chars": len(text)},
            summary={"path": shown, "chars": len(text)},
        )


class AppendNoteTool(_FileTool):
    SPEC = APPEND_SPEC

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        text = str(args.get("text") or "")
        try:
            if not text.strip():
                raise FileAccessError("書き足す文が分かりません")
            if len(text) > NOTE_MAX_CHARS:
                raise FileAccessError("書き足す文が長すぎます")
            # 拡張子を省いた名前(「テスト」)は resolve が .md でも探す
            path = self._roots.resolve(str(args.get("path") or ""))
            if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
                raise FileAccessError(f"『{path.name}』は書き足せる文字のファイルではありません")
            if path.stat().st_size + len(text.encode()) > READ_MAX_BYTES:
                raise FileAccessError(f"『{path.name}』が大きくなりすぎます(2MB まで)")
            await asyncio.to_thread(_append, path, text)
        except Exception as e:
            return _fail(e)
        shown = self._roots.display(path)
        return ToolResult(
            ok=True,
            data={"path": shown, "full_path": str(path), "added_chars": len(text)},
            summary={"path": shown, "added_chars": len(text)},
        )


class MoveFileTool(_FileTool):
    SPEC = MOVE_SPEC

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        try:
            src = self._roots.resolve(str(args.get("src") or ""))
            if not src.is_file():
                raise FileAccessError("移せるのはファイルだけです")
            dest = self._roots.resolve(str(args.get("dest") or ""), must_exist=False)
            if dest.is_dir():
                dest = dest / src.name
            elif not dest.suffix and src.suffix:
                dest = dest.with_suffix(src.suffix)  # 「名前を変えて」で拡張子が落ちないように
            if dest.exists():
                raise FileAccessError(f"移す先に『{dest.name}』がもうあります")
            if not dest.parent.is_dir():
                raise FileAccessError("移す先のフォルダがありません")
            # 移す先も、触ってよいフォルダの中でなければならない(resolve で確かめ済み)
            await asyncio.to_thread(shutil.move, str(src), str(dest))
        except Exception as e:
            return _fail(e)
        before, after = self._roots.display(src), self._roots.display(dest)
        return ToolResult(
            ok=True,
            data={"from": before, "to": after, "full_path": str(dest)},
            summary={"from": before, "to": after},
        )


class TrashFileTool(_FileTool):
    SPEC = TRASH_SPEC

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        try:
            path = self._roots.resolve(str(args.get("path") or ""))
            if not path.is_file():
                raise FileAccessError("ゴミ箱へ移せるのはファイルだけです")
            shown = self._roots.display(path)
            await asyncio.to_thread(send2trash, str(path))
        except Exception as e:
            return _fail(e)
        return ToolResult(ok=True, data={"path": shown}, summary={"path": shown})


def _free_name(target: Path) -> Path:
    """同じ名前があれば「名前 (2).md」「名前 (3).md」…と空いている名前にする。"""
    if not target.exists():
        return target
    for n in range(2, 1000):
        cand = target.with_name(f"{target.stem} ({n}){target.suffix}")
        if not cand.exists():
            return cand
    raise FileAccessError("空いている名前が見つかりません")


def _write_new(target: Path, text: str) -> None:
    """新しいファイルとして書く(x モード: 書く直前に誰かが作っていたら失敗して上書きしない)。"""
    with open(target, "x", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _append(path: Path, text: str) -> None:
    """末尾に書き足す。前の中身が改行で終わっていなければ、改行を1つはさむ。"""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        needs_newline = False
        if f.tell() > 0:
            f.seek(-1, os.SEEK_END)
            needs_newline = f.read(1) != b"\n"
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(("\n" if needs_newline else "") + text)


def file_tools(roots: FileRoots) -> list[_FileTool]:
    return [
        SearchFilesTool(roots),
        ReadFileTool(roots),
        WriteNoteTool(roots),
        AppendNoteTool(roots),
        MoveFileTool(roots),
        TrashFileTool(roots),
    ]
