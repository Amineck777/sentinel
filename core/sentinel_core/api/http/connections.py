"""つなぐアプリの窓口(ADR 0133)。画面の「歯車 → 道具 → つなぐアプリ」から使う。

今つなげるのは Google カレンダーだけ(自分で相手を足す画面は作らない。2027-01-02 悠斗の決定)。

- GET    /v1/connections/calendar            今の様子(つながっているか・入れる先・失敗の理由)
- PUT    /v1/connections/calendar/client     Google で作った登録を保存 {client_id, client_secret}
- DELETE /v1/connections/calendar/client     登録を消す(つながっていれば切ってから)
- POST   /v1/connections/calendar/connect    ブラウザでログインを始める(待たずに返る)
- POST   /v1/connections/calendar/cancel     ログインの途中でやめる
- POST   /v1/connections/calendar/disconnect 切る(Google の側の許可も取り消す)
- POST   /v1/connections/calendar/accept     変わった道具の形を確認したので、また使う
- GET    /v1/connections/calendar/calendars  カレンダーの一覧
- PUT    /v1/connections/calendar/target     予定を入れる先 {"calendar_id": 一覧の id か null}

シークレットとトークンは、どの応答にも入れない。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from sentinel_core.secret_store import SecretStoreError
from sentinel_core.tools.mcp.calendar import CalendarConnection, ConnectionFailed
from sentinel_core.tools.mcp.login import LoginError

router = APIRouter(prefix="/connections/calendar")


def _calendar(request: Request) -> CalendarConnection:
    calendar: CalendarConnection = request.app.state.calendar
    return calendar


@contextmanager
def _errors() -> Iterator[None]:
    """起きうる失敗を HTTP の番号に直す(422 = 入力の誤り、502 = 相手の都合、503 = 保存先)。"""
    try:
        yield
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except (ConnectionFailed, LoginError) as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    except SecretStoreError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e


@router.get("")
async def get_status(request: Request) -> dict[str, Any]:
    return await _calendar(request).status()


class ClientPut(BaseModel):
    client_id: str
    client_secret: str


@router.put("/client")
async def put_client(body: ClientPut, request: Request) -> dict[str, Any]:
    with _errors():
        await _calendar(request).set_client(body.client_id, body.client_secret)
    return await _calendar(request).status()


@router.delete("/client")
async def delete_client(request: Request) -> dict[str, Any]:
    with _errors():
        await _calendar(request).clear_client()
    return await _calendar(request).status()


@router.post("/connect")
async def connect(request: Request) -> dict[str, Any]:
    with _errors():
        _calendar(request).connect()
    return await _calendar(request).status()


@router.post("/cancel")
async def cancel(request: Request) -> dict[str, Any]:
    await _calendar(request).cancel()
    return await _calendar(request).status()


@router.post("/disconnect")
async def disconnect(request: Request) -> dict[str, Any]:
    with _errors():
        await _calendar(request).disconnect()
    return await _calendar(request).status()


@router.post("/accept")
async def accept(request: Request) -> dict[str, Any]:
    with _errors():
        await _calendar(request).accept_changes()
    return await _calendar(request).status()


@router.get("/calendars")
async def calendars(request: Request) -> dict[str, Any]:
    with _errors():
        return {"calendars": await _calendar(request).calendars()}


class TargetPut(BaseModel):
    calendar_id: str | None = None


@router.put("/target")
async def put_target(body: TargetPut, request: Request) -> dict[str, Any]:
    with _errors():
        await _calendar(request).choose_calendar(body.calendar_id)
    return await _calendar(request).status()
