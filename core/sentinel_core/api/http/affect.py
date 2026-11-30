"""疑似感情の確認用 API(ADR 0118 の PR1)。

- GET  /v1/affect          今の体の状態(ホルモン7つ・PAD)。?character_id= を省くと今のキャラ
- POST /v1/affect/pulse    ホルモンを手で上げ下げして、動きを確かめる
                           (確認用。PR2 からは気持ちが動かす)

気持ちのタブ(PR6)ができるまでは、PowerShell からこれで中身を見る(MAINTENANCE.md)。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from sentinel_core.api.http.memory import UTF8JSONResponse
from sentinel_core.emotion.body import PULSED

router = APIRouter(default_response_class=UTF8JSONResponse)


def _character(request: Request, character_id: str | None) -> str:
    cid = character_id or request.app.state.characters.active_id
    if not cid:
        raise HTTPException(409, "汎用モード(キャラなし)には疑似感情がありません")
    return str(cid)


@router.get("/affect")
async def get_affect(request: Request, character_id: str | None = None) -> dict[str, Any]:
    cid = _character(request, character_id)
    snap = request.app.state.affect.snapshot(cid)
    if snap is None:
        raise HTTPException(404, f"疑似感情がありません(無効、または Pack が無い): {cid}")
    return dict(snap)


class PulseIn(BaseModel):
    hormone: str
    # 上げ下げの量(効きやすさを掛ける前)。1 回で動かしすぎないよう ±0.5 まで
    amount: float = Field(ge=-0.5, le=0.5)
    character_id: str | None = None
    half_life_min: float | None = Field(default=None, gt=0)


@router.post("/affect/pulse")
async def post_pulse(request: Request, body: PulseIn) -> dict[str, Any]:
    if body.hormone not in PULSED:
        raise HTTPException(422, f"hormone は {', '.join(PULSED)} のどれか")
    cid = _character(request, body.character_id)
    engine = request.app.state.affect
    row = engine.pulse(
        cid, body.hormone, body.amount, source="manual", half_life_min=body.half_life_min
    )
    if row is None:
        raise HTTPException(404, f"疑似感情がありません(無効、または Pack が無い): {cid}")
    return {"pulse": row, "affect": engine.snapshot(cid)}
