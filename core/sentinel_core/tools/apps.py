"""アプリと URL を開く道具(ADR 0123 PR5)。

| 道具 | 危険度 | 承認の既定 |
| apps.open_app | write | 聞かない(歯車で登録したアプリだけ開ける。登録が許可の代わり) |
| apps.open_url | write | 毎回聞く(http / https だけ。URL がブラウザから外へ出る) |

開けるアプリは、歯車の「道具」でマスターが登録したものだけ(名前とパスの組)。
LLM がパスや実行するコマンドを書く道は作らない(何でも起動できる道具にしないため)。
開くこと自体は OS に任せる(Windows は os.startfile、ほかは open / xdg-open)。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unicodedata
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from sentinel_core.tools.base import ApprovalLevel, Risk, ToolContext, ToolResult, ToolSpec

# 登録したアプリの一覧を kv に置くキー(JSON の [{"name": ..., "path": ...}])
APPS_KEY = "tools.apps.list"
MAX_APPS = 50
NAME_MAX_CHARS = 40
URL_MAX_CHARS = 2000
# 登録できるアプリのファイルの種類(Windows の実行ファイル・ショートカット・URL ショートカット、
# Mac のアプリ、Linux のデスクトップ項目)
APP_SUFFIXES = frozenset({".exe", ".lnk", ".url", ".bat", ".cmd", ".app", ".desktop", ".appref-ms"})


class KV(Protocol):
    def get_state(self, key: str) -> str | None: ...

    def set_state(self, key: str, value: str) -> None: ...


@dataclass(frozen=True)
class AppEntry:
    """登録したアプリ1件。name はマスターが呼ぶ名前(「メモ帳」など)。"""

    name: str
    path: str


def _key(text: str) -> str:
    """名前の比べ方: 全角半角・大文字小文字・空白の違いを無視する。"""
    return "".join(unicodedata.normalize("NFKC", text).lower().split())


class AppList:
    """登録したアプリの一覧(歯車で足し引きする)。"""

    def __init__(self, kv: KV | None) -> None:
        self._kv = kv

    def items(self) -> list[AppEntry]:
        raw = self._kv.get_state(APPS_KEY) if self._kv else None
        try:
            data = json.loads(raw) if raw else []
        except ValueError:  # 壊れた値は空として扱う
            return []
        out: list[AppEntry] = []
        for d in data if isinstance(data, list) else []:
            if isinstance(d, dict) and d.get("name") and d.get("path"):
                out.append(AppEntry(str(d["name"]), str(d["path"])))
        return out

    def set_items(self, entries: list[AppEntry], *, check_exists: bool = True) -> list[AppEntry]:
        """一覧を決め直す。名前が空・重なる・パスが絶対でない・種類が違うものは ValueError。"""
        if self._kv is None:
            raise ValueError("アプリの一覧を保存する場所がありません")
        if len(entries) > MAX_APPS:
            raise ValueError(f"登録できるアプリは {MAX_APPS} 個までです")
        seen: set[str] = set()
        clean: list[AppEntry] = []
        for e in entries:
            name = " ".join(e.name.split())
            if not name or len(name) > NAME_MAX_CHARS:
                raise ValueError(f"アプリの名前は 1〜{NAME_MAX_CHARS} 文字にしてください")
            if _key(name) in seen:
                raise ValueError(f"「{name}」が二つあります")
            seen.add(_key(name))
            path = Path(e.path.strip().strip('"'))
            if not path.is_absolute():
                raise ValueError(f"「{name}」のパスは絶対パスにしてください")
            if path.suffix.lower() not in APP_SUFFIXES:
                raise ValueError(f"「{name}」は実行ファイルかショートカットを選んでください")
            if check_exists and not path.exists():
                raise ValueError(f"「{name}」のファイルが見つかりません: {path}")
            clean.append(AppEntry(name, str(path)))
        self._kv.set_state(
            APPS_KEY,
            json.dumps([{"name": a.name, "path": a.path} for a in clean], ensure_ascii=False),
        )
        return clean

    def find(self, name: str) -> AppEntry | None:
        """名前で探す。ぴったりが無ければ、片方がもう片方を含むものが1つだけのときそれ。"""
        want = _key(name)
        if not want:
            return None
        items = self.items()
        for a in items:
            if _key(a.name) == want:
                return a
        near = [a for a in items if want in _key(a.name) or _key(a.name) in want]
        return near[0] if len(near) == 1 else None


def open_with_os(target: str) -> None:
    """ファイル(アプリ・ショートカット)を OS の決まったやり方で開く。シェルは通さない。"""
    if sys.platform == "win32":
        os.startfile(target)  # type: ignore[attr-defined]  # Windows だけにある
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])  # noqa: S603, S607 - 引数はリストで渡しシェルは使わない
    else:
        subprocess.Popen(["xdg-open", target])  # noqa: S603, S607


def open_in_browser(url: str) -> None:
    webbrowser.open(url, new=2)


def check_url(url: str) -> str | None:
    """開いてよい URL か。だめなら理由を返す(http / https・ホストあり・中に資格情報なし)。"""
    if len(url) > URL_MAX_CHARS:
        return "URL が長すぎます"
    if any(c.isspace() for c in url):
        return "URL に空白が入っています"
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https"):
        return "開けるのは http か https の URL だけです"
    if not parts.hostname:
        return "URL にホスト名がありません"
    if parts.username or parts.password:
        return "ユーザー名やパスワードの入った URL は開きません"
    return None


OPEN_APP_SPEC = ToolSpec(
    id="apps.open_app",
    description="登録してあるアプリを開く(登録の無いアプリは開けない)",
    parameters={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "アプリの名前(登録した名前)"},
        },
        "required": ["name"],
    },
    risk=Risk.WRITE,
    approval=ApprovalLevel.NEVER,
    summary="『{name}』を開きます",
)
OPEN_URL_SPEC = ToolSpec(
    id="apps.open_url",
    description="ウェブページ(http / https の URL)をブラウザで開く",
    parameters={
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "開く URL(https:// から始まるもの)"},
        },
        "required": ["url"],
    },
    risk=Risk.WRITE,
    network=True,
    approval=ApprovalLevel.ALWAYS,
    summary="{url} をブラウザで開きます",
)


class OpenAppTool:
    def __init__(self, apps: AppList, opener: Callable[[str], None] = open_with_os) -> None:
        self._apps = apps
        self._open = opener  # テストでは差し替える

    @property
    def spec(self) -> ToolSpec:
        return OPEN_APP_SPEC

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        name = str(args.get("name") or "")
        app = self._apps.find(name)
        if app is None:
            names = "・".join(a.name for a in self._apps.items()) or "(まだありません)"
            return ToolResult(
                ok=False,
                error=f"「{name}」は登録されていません。登録してあるアプリ: {names}",
                summary={"name": name},
            )
        if not Path(app.path).exists():
            return ToolResult(
                ok=False,
                error=f"「{app.name}」のファイルが見つかりません",
                summary={"name": app.name},
            )
        self._open(app.path)
        return ToolResult(
            ok=True,
            data={"text": f"「{app.name}」を開きました"},
            summary={"name": app.name},
        )


class OpenUrlTool:
    def __init__(self, opener: Callable[[str], None] = open_in_browser) -> None:
        self._open = opener

    @property
    def spec(self) -> ToolSpec:
        return OPEN_URL_SPEC

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        url = str(args.get("url") or "").strip()
        problem = check_url(url)
        if problem:
            return ToolResult(ok=False, error=problem, summary={"url": url[:200]})
        self._open(url)
        return ToolResult(
            ok=True, data={"text": f"{url} をブラウザで開きました"}, summary={"url": url[:200]}
        )
