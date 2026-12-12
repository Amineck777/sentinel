"""アプリ・URL・タイマー・PC の様子の道具と、歯車の「道具」の窓口(ADR 0123 PR5)のテスト。

- 登録したアプリだけ開ける / http(s) 以外の URL は開かない
- タイマーが時間で知らせる・止められる・決まりを超えると断る
- 歯車でオフにした道具は動かず、振り分け役にも見せない
- 段階の選べる範囲(消す道具は「毎回」だけ)
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.db import Store
from sentinel_core.settings import Settings
from sentinel_core.tools.approval import ApprovalPolicy
from sentinel_core.tools.apps import AppEntry, AppList, OpenAppTool, OpenUrlTool, check_url
from sentinel_core.tools.base import ToolContext
from sentinel_core.tools.registry import ToolRegistry
from sentinel_core.tools.system import (
    GetInfoTool,
    SetTimerTool,
    Timer,
    TimerManager,
    describe_span,
)


def run(tool: Any, **args: Any):
    return asyncio.run(tool.run(args, ToolContext()))


@pytest.fixture()
def apps(tmp_path: Path) -> AppList:
    exe = tmp_path / "notepad.exe"
    exe.write_bytes(b"")
    lst = AppList(Store(tmp_path / "t.db"))
    lst.set_items([AppEntry("メモ帳", str(exe)), AppEntry("電卓 アプリ", str(exe))])
    return lst


# --- アプリ ---


def test_app_list_rules(apps: AppList, tmp_path: Path):
    assert [a.name for a in apps.items()] == ["メモ帳", "電卓 アプリ"]
    exe = str(tmp_path / "notepad.exe")
    for bad in (
        [AppEntry("", exe)],
        [AppEntry("a", exe), AppEntry("Ａ", exe)],  # 全角半角だけの違いは同じ名前
        [AppEntry("相対", "notepad.exe")],
        [AppEntry("文書", str(tmp_path / "a.txt"))],  # 実行ファイルでない
        [AppEntry("無い", str(tmp_path / "none.exe"))],
    ):
        with pytest.raises(ValueError):
            apps.set_items(bad)
    assert len(apps.items()) == 2  # 失敗しても一覧は変わらない


def test_find_app(apps: AppList):
    assert apps.find("メモ帳").name == "メモ帳"  # type: ignore[union-attr]
    assert apps.find("電卓").name == "電卓 アプリ"  # type: ignore[union-attr]  # 一部でも1つなら
    assert apps.find("ブラウザ") is None
    assert apps.find("") is None


def test_open_app_only_registered(apps: AppList):
    opened: list[str] = []
    tool = OpenAppTool(apps, opener=opened.append)
    r = run(tool, name="メモ帳")
    assert r.ok and opened == [apps.items()[0].path]
    r = run(tool, name="cmd.exe")
    assert not r.ok and "登録されていません" in (r.error or "") and len(opened) == 1


def test_open_url_rules():
    assert check_url("https://example.com/a?b=1") is None
    for bad in (
        "file:///C:/Windows/system32",
        "javascript:alert(1)",
        "https://user:pw@example.com",
        "https:///nohost",
        "https://exa mple.com",
        "http://" + "a" * 2100,
    ):
        assert check_url(bad), bad
    opened: list[str] = []
    tool = OpenUrlTool(opener=opened.append)
    assert run(tool, url="https://example.com").ok and opened == ["https://example.com"]
    assert not run(tool, url="ftp://example.com").ok and len(opened) == 1


# --- タイマー ---


def test_describe_span():
    assert describe_span(180) == "3分"
    assert describe_span(30) == "30秒"
    assert describe_span(5400) == "1時間30分"
    assert describe_span(90) == "1分30秒"


def test_timer_fires_and_cancels():
    async def scenario() -> list[Timer]:
        fired: list[Timer] = []

        async def on_fire(t: Timer) -> None:
            fired.append(t)

        timers = TimerManager()
        timers.attach(on_fire)
        tool = SetTimerTool(timers)
        r = await tool.run({"minutes": 0.001, "label": "お茶"}, ToolContext(session_id="s"))
        assert r.ok and "お茶" in r.data["text"]
        keep = timers.start(60, "会議")
        assert [t["label"] for t in timers.list()] == ["お茶", "会議"]
        await asyncio.sleep(0.15)
        assert timers.cancel(keep.id) and not timers.cancel(keep.id)
        assert timers.list() == []
        return fired

    fired = asyncio.run(scenario())
    assert [(t.label, t.session_id) for t in fired] == [("お茶", "s")]


def test_timer_limits():
    async def scenario() -> None:
        timers = TimerManager()
        tool = SetTimerTool(timers)
        assert not (await tool.run({"minutes": 0}, ToolContext())).ok
        assert not (await tool.run({"minutes": 24 * 60 + 1}, ToolContext())).ok
        for _ in range(10):
            timers.start(600)
        r = await tool.run({"minutes": 5}, ToolContext())
        assert not r.ok and "10 個" in (r.error or "")
        timers.cancel_all()
        assert timers.list() == []

    asyncio.run(scenario())


def test_get_info_has_date():
    tool = GetInfoTool(now=lambda: datetime(2026, 12, 12, 9, 30))
    r = run(tool)
    assert r.ok and "2026年12月12日(土) 09:30" in r.data["text"]


# --- 歯車でのオン・オフ ---


def test_disabled_tool_is_blocked(apps: AppList, tmp_path: Path):
    store = Store(tmp_path / "p.db")
    policy = ApprovalPolicy(store)
    opened: list[str] = []
    reg = ToolRegistry(store, policy=policy)
    reg.register(OpenAppTool(apps, opener=opened.append))
    policy.set_enabled("apps.open_app", False)
    r = asyncio.run(reg.run("apps.open_app", {"name": "メモ帳"}, ToolContext()))
    assert not r.ok and r.status == "blocked" and opened == []
    policy.set_enabled("apps.open_app", True)
    r = asyncio.run(reg.run("apps.open_app", {"name": "メモ帳"}, ToolContext()))
    assert r.ok and len(opened) == 1


# --- 窓口 ---


class _NoLLM:
    async def stream_chat(self, messages, *, model=None):  # pragma: no cover
        yield ""

    async def is_reachable(self) -> bool:
        return False


def test_tools_endpoints(tmp_path: Path):
    app = create_app(Settings.load(data_dir=tmp_path), token="t", dev=True, llm=_NoLLM())
    h = {"X-Sentinel-Token": "t"}
    exe = tmp_path / "app.exe"
    exe.write_bytes(b"")
    with TestClient(app) as c:
        tools = {t["id"]: t for t in c.get("/v1/tools/settings", headers=h).json()["tools"]}
        assert not any(i.startswith("web.") for i in tools)  # 検索は「調べもの」側
        assert tools["files.trash_file"]["levels"] == ["always"]
        assert tools["files.write_note"]["levels"] == ["always", "session", "never"]
        read = tools["files.read_file"]
        assert read["levels"] == [] and read["level"] is None
        assert tools["apps.open_app"]["level"] == "never"
        assert tools["apps.open_url"]["network"] is True

        r = c.put("/v1/tools/settings/files.trash_file", headers=h, json={"level": "never"})
        assert r.status_code == 422  # 消す道具は下げられない
        r = c.put("/v1/tools/settings/web.search_web", headers=h, json={"enabled": False})
        assert r.status_code == 404
        t = c.put(
            "/v1/tools/settings/files.write_note", headers=h, json={"level": "session"}
        ).json()
        assert t["level"] == "session"
        t = c.put("/v1/tools/settings/apps.open_url", headers=h, json={"enabled": False}).json()
        assert t["enabled"] is False
        assert "apps.open_url" not in {s.id for s in app.state.tool_step.specs()}

        st = c.put(
            "/v1/tools/apps", headers=h, json={"apps": [{"name": "エディタ", "path": str(exe)}]}
        ).json()
        assert st["apps"] == [{"name": "エディタ", "path": str(exe)}]
        r = c.put("/v1/tools/apps", headers=h, json={"apps": [{"name": "x", "path": "rel.exe"}]})
        assert r.status_code == 422

        assert c.get("/v1/tools/timers", headers=h).json() == {"timers": []}
        assert c.delete("/v1/tools/timers/nope", headers=h).status_code == 404
        hist = c.get("/v1/tools/history", headers=h).json()
        assert hist == {"calls": [], "approvals": []}


def test_timer_done_event(tmp_path: Path):
    """時間が来たら、決まったセリフで timer_done を送る(名前があれば名前、無ければ長さ)。"""
    app = create_app(Settings.load(data_dir=tmp_path), token="t", dev=True, llm=_NoLLM())
    with TestClient(app) as c:

        async def fire() -> list[dict[str, Any]]:
            q = app.state.hub.subscribe()
            on_fire = app.state.timers._on_fire
            now = datetime.now()
            await on_fire(Timer(id="a", label="お茶", seconds=180, due_at=now))
            await on_fire(Timer(id="b", label="", seconds=180, due_at=now))
            got = []
            while not q.empty():
                e = q.get_nowait()
                if e and e.get("type") == "timer_done":
                    got.append(e)
            return got

        events = c.portal.call(fire)  # type: ignore[union-attr]
    assert [e["line"] for e in events] == [
        "マスター、お茶の時間になりました。",
        "マスター、3分経ちました。お時間です。",
    ]
