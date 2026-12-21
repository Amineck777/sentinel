from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel

from sentinel_core import __version__

router = APIRouter()


@router.get("/system/health")
async def health(request: Request) -> dict[str, Any]:
    llm_ok = await request.app.state.llm.is_reachable()
    return {
        "status": "ok",
        "version": __version__,
        "llm_reachable": llm_ok,
        "active_character": request.app.state.characters.active_id,
        "chat_model": request.app.state.chat.active_model(),
    }


@router.get("/system/startup")
async def startup(request: Request) -> dict[str, Any]:
    """起動画面が見に来る、起動の進み具合(3段階と待ち方の秒数)。ADR 0127。"""
    return request.app.state.startup.status()  # type: ignore[no-any-return]


class StartupSettingsIn(BaseModel):
    warmup: bool  # 起動時にエヴァを先に起こすか(歯車 → エヴァの行動)


@router.get("/system/startup/settings")
async def get_startup_settings(request: Request) -> dict[str, bool]:
    return request.app.state.startup.settings_json()  # type: ignore[no-any-return]


@router.patch("/system/startup/settings")
async def patch_startup_settings(request: Request, body: StartupSettingsIn) -> dict[str, bool]:
    # 次の起動から効く(今の起動の先読みはもう済んでいるか、走っている)
    request.app.state.startup.set_warmup(body.warmup)
    return request.app.state.startup.settings_json()  # type: ignore[no-any-return]


@router.get("/system/vitals")
async def vitals(request: Request) -> dict[str, Any]:
    """PC の様子(CPU・RAM・GPU・VRAM・モデルの GPU 載り・返事の速さ)。ADR 0128 PR3。

    チャット窓が2秒ごとに見に来る。読めない項目は null(NVIDIA でない PC の GPU など)。
    """
    return await request.app.state.vitals.snapshot()  # type: ignore[no-any-return]
