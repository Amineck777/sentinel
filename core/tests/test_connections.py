"""つなぐアプリ(Google カレンダーへの MCP の接続。ADR 0133)のテスト。

本物の Google には出ない。MCP の相手は、公式 SDK のサーバーをこの場で立てる。
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from sentinel_core.api.app import create_app
from sentinel_core.auth import TOKEN_HEADER
from sentinel_core.settings import Settings
from sentinel_core.tools.mcp.calendar import (
    GOOGLE_CALENDAR,
    NOT_REACHED,
    CalendarConnection,
    ConnectionFailed,
)
from sentinel_core.tools.mcp.login import LoginError, OAuthLogin, Service
from sentinel_core.tools.mcp.pins import changed, fingerprint

CLIENT_ID = "abc.apps.googleusercontent.com"
SECRET = "GOCSPX-himitsu"


class FakeKV:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def get_state(self, key: str) -> str | None:
        return self.data.get(key)

    def set_state(self, key: str, value: str) -> None:
        self.data[key] = value


class FakeLogin:
    """ブラウザを開かないログインの係。"""

    def __init__(self) -> None:
        self.client: str | None = CLIENT_ID
        self.now = "disconnected"
        self.fail: str | None = None
        self.gate: asyncio.Event | None = None  # 置くと、ここでログインの途中のまま待つ

    def client_id(self) -> str | None:
        return self.client

    def set_client(self, client_id: str | None, client_secret: str | None) -> None:
        self.client = client_id

    async def state(self) -> str:
        return self.now

    async def login(self, timeout_sec: float) -> None:
        if self.gate:
            await self.gate.wait()
        if self.fail:
            raise LoginError(self.fail)
        self.now = "connected"

    async def logout(self) -> None:
        self.now = "disconnected"

    def auth(self) -> Any:
        return None


def make_server(*, extra_arg: bool = False, broken: bool = False) -> MCPServer:
    """Google のサーバーのまね。extra_arg なら create_event の引数の形を変える。"""
    server = MCPServer("fake-calendar", log_level="ERROR")
    read = ToolAnnotations(read_only_hint=True)

    @server.tool(annotations=read)
    def list_calendars(pageSize: int = 100) -> dict[str, Any]:  # noqa: N803
        if broken:
            raise RuntimeError("API has not been used in project")
        return {
            "calendars": [
                {"id": "me@example.com", "summary": "自分"},
                {"id": "shigoto@example.com"},
            ]
        }

    @server.tool(annotations=read)
    def list_events(startTime: str = "") -> dict[str, Any]:  # noqa: N803
        return {"events": []}

    @server.tool(annotations=read)
    def search_events(query: str) -> dict[str, Any]:
        return {"events": []}

    if extra_arg:

        @server.tool(name="create_event")
        def create_event2(summary: str, notifyEveryone: bool) -> dict[str, Any]:  # noqa: N803
            return {"id": "x"}
    else:

        @server.tool()
        def create_event(summary: str) -> dict[str, Any]:
            return {"id": "1", "summary": summary}

    @server.tool()
    def delete_event(eventId: str) -> dict[str, Any]:  # noqa: N803
        raise AssertionError("使わない道具が呼ばれた")

    return server


class Setup:
    def __init__(self, **server: Any) -> None:
        self.kv = FakeKV()
        self.login = FakeLogin()
        self.server = make_server(**server)
        self.opened = 0
        self.conn = CalendarConnection(self.kv, self.login, timeout_sec=5, make_client=self._client)

    def _client(self) -> Any:
        self.opened += 1
        return Client(self.server)

    async def connect(self) -> dict[str, Any]:
        self.conn.connect()
        while (await self.conn.status())["state"] == "connecting":
            await asyncio.sleep(0.01)
        return await self.conn.status()


def run(coro: Awaitable[Any]) -> Any:
    async def main() -> Any:
        return await coro

    return asyncio.run(main())


# --- 道具の形の指紋 ---


def test_fingerprint_ignores_notes_but_not_an_argument_named_description() -> None:
    base = {"type": "object", "properties": {"description": {"type": "string"}}}
    reworded = {
        "type": "object",
        "description": "言い回しを直した",
        "properties": {"description": {"type": "string", "description": "予定の説明"}},
    }
    dropped = {"type": "object", "properties": {}}
    assert fingerprint(base, {}) == fingerprint(reworded, {"title": "新しい題"})
    assert fingerprint(base, {}) != fingerprint(dropped, {})
    # 「読むだけ」が外れたら、形が同じでも違うとみなす
    assert fingerprint(base, {"read_only_hint": True}) != fingerprint(base, {})


def test_changed_lists_altered_and_missing_tools() -> None:
    assert changed({"a": "1", "b": "2", "c": "3"}, {"a": "1", "b": "x"}) == ["b", "c"]


# --- つなぐ・使う・切る ---


def test_connect_then_call() -> None:
    async def body() -> None:
        s = Setup()
        assert (await s.conn.status())["state"] == "disconnected"
        assert s.opened == 0  # 様子を見るだけでは外へつながない
        got = await s.connect()
        assert (got["state"], got["error"]) == ("connected", None)
        assert [c["name"] for c in await s.conn.calendars()] == ["自分", "shigoto@example.com"]
        assert (await s.conn.call("create_event", {"summary": "歯医者"}))["id"] == "1"
        with pytest.raises(ValueError):
            await s.conn.call("delete_event", {"eventId": "1"})

    run(body())


def test_call_without_login_does_not_go_outside() -> None:
    s = Setup()
    with pytest.raises(ConnectionFailed, match="ログインしていません"):
        run(s.conn.call("list_events", {}))
    assert s.opened == 0


def test_connect_reports_login_failure_and_disabled_api() -> None:
    async def body() -> None:
        s = Setup()
        s.login.fail = "許可されませんでした。"
        got = await s.connect()
        assert (got["state"], got["error"]) == ("disconnected", "許可されませんでした。")

        broken = Setup(broken=True)
        got = await broken.connect()
        assert "Calendar MCP API" in got["error"]
        assert "has not been used" not in got["error"]  # 相手の文は画面に出さない

    run(body())


def test_cancel_while_waiting_for_browser() -> None:
    async def body() -> None:
        s = Setup()
        s.login.gate = asyncio.Event()
        s.conn.connect()
        await asyncio.sleep(0)
        assert (await s.conn.status())["state"] == "connecting"
        await s.conn.cancel()
        assert (await s.conn.status())["state"] == "disconnected"

    run(body())


def test_changed_tool_stops_until_accepted() -> None:
    """形の変わった道具だけが止まり、ほかは使える。確認したら戻る。"""

    async def body() -> None:
        s = Setup()
        await s.connect()
        s.server = make_server(extra_arg=True)
        # 見直しの間隔が過ぎていなければ、一覧は取り直さない。ここでは過ぎたことにする
        s.conn._checked_at = time.monotonic() - 999_999
        assert await s.conn.call("list_events", {}) == {"events": []}
        status = await s.conn.status()
        assert (status["state"], status["changed"]) == ("changed", ["create_event"])
        with pytest.raises(ConnectionFailed, match="形が変わった"):
            await s.conn.call("create_event", {"summary": "x"})
        await s.conn.accept_changes()
        assert (await s.conn.status())["state"] == "connected"

    run(body())


def test_choose_calendar_and_disconnect_forgets_it() -> None:
    async def body() -> None:
        s = Setup()
        await s.connect()
        await s.conn.choose_calendar("me@example.com")
        assert s.conn.calendar() == {"id": "me@example.com", "name": "自分"}
        with pytest.raises(ValueError):
            await s.conn.choose_calendar("dareka@example.com")
        await s.conn.disconnect()
        assert s.conn.calendar() is None
        assert (await s.conn.status())["has_client"]  # 登録は残す(つなぎ直しが楽なように)

    run(body())


def test_unreachable_server_becomes_fixed_line() -> None:
    async def body() -> None:
        kv, login = FakeKV(), FakeLogin()
        login.now = "connected"
        nowhere = replace(GOOGLE_CALENDAR, url="http://127.0.0.1:9/mcp")
        conn = CalendarConnection(kv, login, service=nowhere, timeout_sec=5)
        with pytest.raises(ConnectionFailed) as e:
            await conn.call("list_events", {})
        assert str(e.value) == NOT_REACHED

    run(body())


# --- 画面の窓口 ---


@pytest.fixture
def api(tmp_path: Path) -> Iterator[tuple[TestClient, Setup]]:
    app = create_app(Settings(data_dir=tmp_path), token="t", dev=True)
    setup = Setup()
    setup.login.client = None
    app.state.calendar = setup.conn
    with TestClient(app, headers={TOKEN_HEADER: "t"}) as client:
        yield client, setup


def test_api_flow(api: tuple[TestClient, Setup]) -> None:
    client, _ = api
    base = "/v1/connections/calendar"
    assert client.get(base).json()["state"] == "no_client"
    assert client.post(f"{base}/connect").status_code == 422
    bad = client.put(f"{base}/client", json={"client_id": "x", "client_secret": "y"})
    assert bad.status_code == 422
    saved = client.put(f"{base}/client", json={"client_id": CLIENT_ID, "client_secret": SECRET})
    assert saved.json()["state"] == "disconnected"
    assert SECRET not in saved.text
    assert client.get(f"{base}/calendars").status_code == 502  # まだつないでいない
    client.post(f"{base}/connect")
    for _ in range(200):
        if client.get(base).json()["state"] != "connecting":
            break
        time.sleep(0.01)
    assert client.get(base).json()["state"] == "connected"
    got = client.put(f"{base}/target", json={"calendar_id": "me@example.com"}).json()
    assert got["calendar"]["name"] == "自分"
    assert client.post(f"{base}/disconnect").json()["state"] == "disconnected"
    assert client.delete(f"{base}/client").json()["state"] == "no_client"


# --- ログインの通し(この場に立てた相手に、本物の SDK の手順でログインする) ---


class FakeGoogle:
    """ログインのサーバーと MCP サーバーを1つで兼ねる、手元だけのまね。"""

    def __init__(self) -> None:
        self.scopes = "events calendars"
        self.token = "access-1"
        self.revoked: list[str] = []
        server = make_server()

        def route(path: str, method: str = "GET") -> Callable[[Any], Any]:
            return server.custom_route(path, methods=[method])

        @route("/.well-known/oauth-protected-resource/mcp")
        async def resource(_: Request) -> Response:
            return JSONResponse(
                {"resource": f"{self.base}/mcp", "authorization_servers": [self.base]}
            )

        @route("/.well-known/oauth-authorization-server")
        async def metadata(_: Request) -> Response:
            return JSONResponse(
                {
                    "issuer": self.base,
                    "authorization_endpoint": f"{self.base}/authorize",
                    "token_endpoint": f"{self.base}/token",
                    "revocation_endpoint": f"{self.base}/revoke",
                    "response_types_supported": ["code"],
                    "code_challenge_methods_supported": ["S256"],
                    "token_endpoint_auth_methods_supported": ["client_secret_post"],
                }
            )

        @route("/token", "POST")
        async def token(request: Request) -> Response:
            form = parse_qs((await request.body()).decode())
            if form.get("client_secret") != [SECRET]:
                return JSONResponse({"error": "invalid_client"}, status_code=401)
            return JSONResponse(
                {
                    "access_token": self.token,
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "refresh_token": "refresh-1",
                    "scope": self.scopes,
                }
            )

        @route("/revoke", "POST")
        async def revoke(request: Request) -> Response:
            self.revoked.append((await request.body()).decode())
            return Response()

        inner = server.streamable_http_app()

        async def guarded(scope: Any, receive: Any, send: Any) -> None:
            # /mcp だけは、正しいトークンが無ければ断る
            if scope["type"] == "http" and scope["path"] == "/mcp":
                sent = dict(scope["headers"]).get(b"authorization", b"").decode()
                if sent != f"Bearer {self.token}":
                    await Response(status_code=401)(scope, receive, send)
                    return
            await inner(scope, receive, send)

        self._server = uvicorn.Server(uvicorn.Config(guarded, port=0, log_level="error"))
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self.base = ""

    def __enter__(self) -> FakeGoogle:
        self._thread.start()
        while not self._server.started:
            time.sleep(0.01)
        self.base = f"http://127.0.0.1:{self._server.servers[0].sockets[0].getsockname()[1]}"
        return self

    def __exit__(self, *_: object) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)


async def _browser(url: str) -> None:
    """ブラウザのまね。ログイン画面の URL を受け取り、許可したとして受け口へ戻る。"""
    async with httpx.AsyncClient() as http:
        start = await http.get(url)  # 受け口が、相手のログイン画面へ案内する
        asked = parse_qs(urlsplit(start.headers["location"]).query)
        assert asked["access_type"] == ["offline"]
        back = asked["redirect_uri"][0]
        await http.get(back, params={"code": "code-1", "state": asked["state"][0]})


def _real_login(google: FakeGoogle, folder: Path, secret: str = SECRET) -> OAuthLogin:
    keys: dict[str, str | None] = {}
    service = Service(
        id="t",
        url=f"{google.base}/mcp",
        issuer=google.base,
        scopes=("events", "calendars"),
        params={"access_type": "offline"},
    )
    login = OAuthLogin(
        service, folder, get_key=keys.get, set_key=keys.__setitem__, open_url=_browser
    )
    login.set_client(CLIENT_ID, secret)
    return login


def test_oauth_login_end_to_end(tmp_path: Path) -> None:
    async def body(google: FakeGoogle) -> None:
        login = _real_login(google, tmp_path)
        assert await login.state() == "disconnected"
        assert not list(tmp_path.iterdir())  # つなぐまではファイルも作らない
        service = replace(GOOGLE_CALENDAR, url=f"{google.base}/mcp")
        conn = CalendarConnection(FakeKV(), login, service=service, timeout_sec=5)
        conn.connect()
        while (await conn.status())["state"] == "connecting":
            await asyncio.sleep(0.01)
        assert await conn.status() | {"calendar": None} == {
            "id": "google_calendar",
            "state": "connected",
            "has_client": True,
            "calendar": None,
            "changed": [],
            "error": None,
        }
        # ファイルに、トークンもシークレットも読める形では残らない
        saved = b"".join(p.read_bytes() for p in tmp_path.iterdir())
        assert saved
        for word in ("access-1", "refresh-1", SECRET):
            assert word.encode() not in saved

        # 相手がトークンを受け付けなくなり、取り直しても駄目なら、つなぎ直しを頼む
        google.token = "access-2"
        assert len(await conn.calendars()) == 2  # 1回は自動で取り直せる
        google_token, google.token = google.token, "someone-elses"
        login.set_client(CLIENT_ID, "wrong")
        with pytest.raises(ConnectionFailed):
            await conn.calendars()
        google.token = google_token
        login.set_client(CLIENT_ID, SECRET)

        await conn.disconnect()
        assert google.revoked  # 相手の側の許可も取り消す
        assert await login.state() == "disconnected"

    with FakeGoogle() as google:
        asyncio.run(body(google))


def test_oauth_login_failures_are_explained(tmp_path: Path) -> None:
    async def body(google: FakeGoogle) -> None:
        with pytest.raises(LoginError, match="シークレットが違う"):
            await _real_login(google, tmp_path / "a", secret="wrong").login(5)
        # 許可の画面でチェックを外したとき。足りないまま「つながった」にしない
        google.scopes = "events"
        partial = _real_login(google, tmp_path / "b")
        with pytest.raises(LoginError, match="チェックをすべて付けた"):
            await partial.login(5)
        assert await partial.state() == "disconnected"

    with FakeGoogle() as google:
        asyncio.run(body(google))
