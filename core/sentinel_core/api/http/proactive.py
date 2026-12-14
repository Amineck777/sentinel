"""声かけの窓口(エヴァから話しかける機能。ADR 0124)。

- GET   /v1/proactive            設定・今の様子(黙っている理由・次に話せる時刻・最近の声かけ)
- PATCH /v1/proactive/settings   歯車 → 声かけ の設定を変える(PR5 で画面を付ける)
- POST  /v1/presence             シェルからの様子(操作の有無・全画面・アバター窓。PR2 で送り始める)
- POST  /v1/proactive/snooze     「あとで」(minutes を省けば歯車の長さ)。
                                 log_id があればその声かけに付ける
- POST  /v1/proactive/resume     「あとで」を取り消す
- POST  /v1/proactive/try        「声かけを試す」(決まりを通さず、今すぐ1回言う。記録しない)
- GET   /v1/proactive/reminders        待っているリマインダー(PR5。歯車の一覧)
- DELETE /v1/proactive/reminders/{id}  リマインダーを取り消す
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from sentinel_core.emotion.engine.base import to_iso
from sentinel_core.proactive.presence import PresenceReport
from sentinel_core.proactive.service import ProactiveService, local_now

router = APIRouter()


def _service(request: Request) -> ProactiveService:
    return request.app.state.proactive  # type: ignore[no-any-return]


@router.get("/proactive")
async def get_proactive(request: Request) -> dict[str, Any]:
    return _service(request).status()


@router.patch("/proactive/settings")
async def patch_settings(request: Request, body: dict[str, Any]) -> dict[str, Any]:
    service = _service(request)
    try:
        service.settings.update(body)
    except (ValueError, TypeError) as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return service.settings.to_json()


class PresenceIn(BaseModel):
    idle_seconds: float = Field(ge=0, le=60 * 60 * 24 * 30)
    fullscreen: bool = False
    avatar_visible: bool = True


@router.post("/presence")
async def post_presence(request: Request, body: PresenceIn) -> dict[str, bool]:
    _service(request).on_presence(
        PresenceReport(
            idle_seconds=body.idle_seconds,
            fullscreen=body.fullscreen,
            avatar_visible=body.avatar_visible,
        )
    )
    return {"ok": True}


class SnoozeIn(BaseModel):
    minutes: float | None = Field(default=None, ge=1, le=24 * 60)
    log_id: str | None = None


@router.post("/proactive/snooze")
async def post_snooze(request: Request, body: SnoozeIn) -> dict[str, Any]:
    until = _service(request).snooze(body.minutes, body.log_id)
    return {"snoozed_until": to_iso(until)}


@router.post("/proactive/resume")
async def post_resume(request: Request) -> dict[str, bool]:
    _service(request).resume()
    return {"ok": True}


class TryIn(BaseModel):
    trigger: str


@router.post("/proactive/try")
async def post_try(request: Request, body: TryIn) -> dict[str, Any]:
    try:
        event = await _service(request).try_now(body.trigger)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    if event is None:
        raise HTTPException(status_code=409, detail="キャラを選んでいないので話しかけられません")
    return event


@router.get("/proactive/reminders")
async def get_reminders(request: Request) -> dict[str, Any]:
    service = _service(request)
    return {"reminders": service.reminders.pending(request.app.state.characters.active_id)}


@router.delete("/proactive/reminders/{reminder_id}")
async def delete_reminder(request: Request, reminder_id: str) -> dict[str, bool]:
    if not _service(request).reminders.finish(reminder_id, "cancelled", local_now()):
        raise HTTPException(status_code=404, detail="そのリマインダーはもうありません")
    return {"ok": True}
