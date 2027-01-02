"""Google カレンダーへの接続(ADR 0133)。Google 公式の MCP サーバーを使う。

ここは「つなぐ・切る・呼ぶ」だけを受け持つ。エヴァに見せる日本語の道具(予定を見る など)は、
この上に別に作る。相手の道具の名前や英語の説明を、そのまま LLM に見せないため。

起動のときはつながない。使うたびに短くつなぎ、終わったら切る(つなぎっぱなしの管理をなくす)。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from sentinel_core.tools.mcp.login import Login, LoginError, Service
from sentinel_core.tools.mcp.pins import changed, fingerprint
from sentinel_core.tools.web.config import KV

log = logging.getLogger("sentinel.connections")

T = TypeVar("T")

_SCOPE = "https://www.googleapis.com/auth/"
GOOGLE_CALENDAR = Service(
    id="google_calendar",
    url="https://calendarmcp.googleapis.com/mcp/v1",
    issuer="https://accounts.google.com",
    # 予定を見る・入れるのに要る分と、カレンダーの一覧を見る分だけを頼む
    scopes=(f"{_SCOPE}calendar.events", f"{_SCOPE}calendar.calendarlist.readonly"),
    # offline + consent: 1時間で切れるトークンを、あとから自動で取り直せるようにする
    params={"access_type": "offline", "prompt": "consent"},
)
# 使う道具。これ以外(削除・出欠の返事など)は、相手が用意していても呼ばない
USED_TOOLS = ("list_calendars", "list_events", "search_events", "create_event")

PINS_KEY = "connections.google_calendar.pins"
CALENDAR_KEY = "connections.google_calendar.calendar"

NOT_REACHED = "カレンダーにつながりませんでした。"


class ConnectionFailed(Exception):
    """つながらない・使えない。文はそのまま画面やエヴァの返事の材料にする。"""


class CalendarConnection:
    def __init__(
        self,
        kv: KV,
        login: Login,
        *,
        service: Service = GOOGLE_CALENDAR,
        timeout_sec: float = 10,
        login_timeout_sec: float = 300,
        recheck_sec: float = 3600,
        make_client: Callable[[], Any] | None = None,
    ) -> None:
        self._kv = kv
        self._login = login
        self._service = service
        self._timeout = timeout_sec
        self._login_timeout = login_timeout_sec
        self._recheck = recheck_sec
        self._make_client = make_client or self._http_client
        self._task: asyncio.Task[None] | None = None  # ログインの途中なら入っている
        self._error: str | None = None  # 直近の「つなぐ」の失敗。画面に出す
        self._needs_login = False  # 使ってみたら、ログインし直しが要ると言われた
        self._checked_at: float | None = None  # 道具の形を最後に見た時刻
        self._changed: list[str] = []  # 形が変わっていた道具(確認待ち)

    # --- 画面に見せる様子 ---

    async def status(self) -> dict[str, Any]:
        """今の様子。state は画面の表示と、道具を使ってよいかの判断に使う。

        no_client(登録がまだ)/ disconnected / connecting / connected / expired / changed
        """
        error = self._error
        try:
            state = await self._state()
        except LoginError as e:
            state, error = "disconnected", str(e)
        return {
            "id": self._service.id,
            "state": state,
            "has_client": self._login.client_id() is not None,
            "calendar": self.calendar(),
            "changed": self._changed,
            "error": error,
        }

    async def _state(self) -> str:
        if self._task is not None:
            return "connecting"
        if self._login.client_id() is None:
            return "no_client"
        state = await self._login.state()
        if state != "connected":
            return state
        if self._needs_login:
            return "expired"
        return "changed" if self._changed else "connected"

    # --- 登録・つなぐ・切る ---

    async def set_client(self, client_id: str, client_secret: str) -> None:
        """Google で作った登録を保存する。形がおかしければ ValueError。"""
        client_id, client_secret = client_id.strip(), client_secret.strip()
        if not client_id.endswith(".apps.googleusercontent.com"):
            raise ValueError(
                "クライアント ID は「.apps.googleusercontent.com」で終わる文字列です。"
            )
        if not client_secret or len(client_secret.split()) != 1:
            raise ValueError("クライアント シークレットを入れてください。")
        # 前の登録で取ったトークンは新しい登録では使えないので、先に切る
        await self.disconnect()
        self._login.set_client(client_id, client_secret)

    async def clear_client(self) -> None:
        await self.disconnect()
        self._login.set_client(None, None)

    def connect(self) -> None:
        """ログインを裏で始める。待たずに戻り、画面は status で終わりを知る。

        ブラウザでの操作は数分かかることがあり、その間 HTTP の返事を待たせないため。
        """
        if self._login.client_id() is None:
            raise ValueError("先に、クライアント ID とシークレットを保存してください。")
        if self._task is None:
            self._error = None
            self._task = asyncio.create_task(self._connect())

    async def _connect(self) -> None:
        try:
            await self._login.login(self._login_timeout)
            self._needs_login = False
            # 形を覚え直し、実際に一度呼んでみる(ログインだけ済んで、使えないことがあるため。
            # 例: Google の側で Calendar の API が有効になっていない)
            await self._with_client(self._pin)
            try:
                await self.call("list_calendars", {"pageSize": 1})
            except ConnectionFailed as e:
                raise ConnectionFailed(
                    "ログインはできましたが、カレンダーを読めませんでした。Google の側で"
                    "「Google Calendar API」と「Calendar MCP API」が有効か確かめてください。"
                ) from e
        except (LoginError, ConnectionFailed) as e:
            self._error = str(e)
        except Exception:  # 裏の仕事なので、ここで受けないと画面が「接続中」のまま戻らない
            log.exception("カレンダーの接続で予期しない失敗")
            self._error = "つなぐ途中で問題が起きました。もう一度お試しください。"
        finally:
            self._task = None

    async def cancel(self) -> None:
        """ログインの途中なら取りやめる(受け口も閉じる)。"""
        task = self._task
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def disconnect(self) -> None:
        """切る。トークンと、覚えた道具の形・カレンダーの選択を消す(登録は残す)。"""
        await self.cancel()
        await self._login.logout()
        self._kv.set_state(PINS_KEY, "")
        self._kv.set_state(CALENDAR_KEY, "")
        self._error, self._needs_login = None, False
        self._changed, self._checked_at = [], None

    async def aclose(self) -> None:
        await self.cancel()

    # --- 予定を入れるカレンダー ---

    def calendar(self) -> dict[str, str] | None:
        """選んであるカレンダー({id, name})。None なら自分のメインのカレンダー。"""
        try:
            got = json.loads(self._kv.get_state(CALENDAR_KEY) or "null")
        except ValueError:
            return None
        return got if isinstance(got, dict) else None

    async def calendars(self) -> list[dict[str, str]]:
        """カレンダーの一覧(画面の選ぶ欄に出す)。"""
        data = await self.call("list_calendars", {"pageSize": 250})
        items = data.get("calendars")
        return [
            {"id": str(c["id"]), "name": str(c.get("summary") or c["id"])}
            for c in (items if isinstance(items, list) else [])
            if isinstance(c, dict) and c.get("id")
        ]

    async def choose_calendar(self, calendar_id: str | None) -> None:
        """予定を入れる先を決める。一覧に無いものは ValueError。"""
        if not calendar_id:
            self._kv.set_state(CALENDAR_KEY, "")
            return
        for item in await self.calendars():
            if item["id"] == calendar_id:
                self._kv.set_state(CALENDAR_KEY, json.dumps(item, ensure_ascii=False))
                return
        raise ValueError("そのカレンダーは見つかりませんでした。")

    # --- 道具を呼ぶ ---

    async def accept_changes(self) -> None:
        """マスターが確認したので、今の形を覚え直して使えるようにする。"""
        await self._with_client(self._pin)

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """相手の道具を1つ呼び、結果を返す。だめなら ConnectionFailed。"""
        if name not in USED_TOOLS:
            raise ValueError(f"使わないと決めている道具です: {name}")
        if self._needs_login or await self._login_state() != "connected":
            raise ConnectionFailed(
                "カレンダーにログインしていません。歯車の「道具」からつないでください。"
            )

        async def work(client: Any) -> dict[str, Any]:
            await self._check(client)
            if name in self._changed:
                raise ConnectionFailed(
                    "カレンダーの道具の形が変わったので止めています。"
                    "歯車の「道具」で確認してください。"
                )
            result = await client.call_tool(name, args)
            if result.is_error:
                # 相手のエラーの文は外部の文なので記録だけにし、返事の材料には混ぜない
                log.warning("カレンダーの %s が失敗: %s", name, _text(result)[:300])
                raise ConnectionFailed("カレンダーが頼みを受け付けませんでした。")
            return _data(result)

        return await self._with_client(work)

    async def _login_state(self) -> str:
        try:
            return await self._login.state()
        except LoginError as e:
            raise ConnectionFailed(str(e)) from e

    async def _check(self, client: Any) -> None:
        """ときどき道具の形を見直す。毎回だと、そのたびに一覧の往復が増えて遅くなる。"""
        now = time.monotonic()
        if self._checked_at is not None and now - self._checked_at < self._recheck:
            return
        try:
            pinned = json.loads(self._kv.get_state(PINS_KEY) or "{}")
        except ValueError:
            pinned = {}
        if set(pinned) != set(USED_TOOLS):
            # 覚えが無い(つないだ直後に落ちた・使う道具を増やした)。今の形から覚え始める
            await self._pin(client)
            return
        self._changed = changed(pinned, await self._fingerprints(client))
        self._checked_at = now

    async def _pin(self, client: Any) -> None:
        marks = await self._fingerprints(client)
        missing = [name for name in USED_TOOLS if name not in marks]
        if missing:
            raise ConnectionFailed(f"カレンダーに、要る道具がありません({'・'.join(missing)})。")
        self._kv.set_state(PINS_KEY, json.dumps(marks))
        self._changed, self._checked_at = [], time.monotonic()

    async def _fingerprints(self, client: Any) -> dict[str, str]:
        """使う道具だけの指紋。"""
        listed = await client.list_tools()
        return {
            t.name: fingerprint(t.input_schema, t.annotations.model_dump() if t.annotations else {})
            for t in listed.tools
            if t.name in USED_TOOLS
        }

    async def _with_client(self, work: Callable[[Any], Awaitable[T]]) -> T:
        """つないで仕事をし、切る。起きうる失敗をここで ConnectionFailed にそろえる。"""
        try:
            # 全体の締め切り。相手が黙ったまま、返事がいつまでも出ないのを防ぐ
            async with asyncio.timeout(self._timeout), self._make_client() as client:
                return await work(client)
        except Exception as e:
            raise self._explain(e) from e

    def _explain(self, error: Exception) -> Exception:
        """起きた失敗を、見せてよい文の ConnectionFailed に直す。知らない失敗はそのまま返す。"""
        import httpx2
        from mcp.client.oauth import AuthorizationRequiredError, OAuthError
        from mcp.shared.exceptions import MCPError

        causes = _leaves(error)
        for cause in causes:
            if isinstance(cause, ConnectionFailed):
                return cause
            if isinstance(cause, LoginError):
                return ConnectionFailed(str(cause))
            if isinstance(cause, AuthorizationRequiredError):
                self._needs_login = True
                return ConnectionFailed(
                    "カレンダーのログインが切れています。歯車の「道具」からつなぎ直してください。"
                )
        expected = (OAuthError, MCPError, httpx2.HTTPError, TimeoutError, OSError)
        if all(isinstance(c, expected) for c in causes):
            log.warning("カレンダーにつながりません: %s", [type(c).__name__ for c in causes])
            return ConnectionFailed(NOT_REACHED)
        return error

    def _http_client(self) -> Any:
        from mcp import Client

        return Client(
            self._service.url,
            auth=self._login.auth(),
            read_timeout_seconds=self._timeout,
            # 結果の形の検査は使わない。検査のために一覧の往復が増えるし、
            # 受け取った側で欄の有無を確かめながら読むので、形が違っても壊れない
            validate_tool_results=False,
        )


def _leaves(error: BaseException) -> list[BaseException]:
    """まとめられた例外をほどく。SDK の中は並行して動くので、失敗が束(ExceptionGroup)で届く。"""
    if isinstance(error, BaseExceptionGroup):
        return [leaf for e in error.exceptions for leaf in _leaves(e)]
    return [error]


def _text(result: Any) -> str:
    return " ".join(str(getattr(c, "text", "")) for c in result.content)


def _data(result: Any) -> dict[str, Any]:
    """結果の中身。決まった形の欄が無ければ、文の欄の JSON を読む(MCP の古い形)。"""
    if isinstance(result.structured_content, dict):
        return result.structured_content
    try:
        got = json.loads(_text(result))
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}
