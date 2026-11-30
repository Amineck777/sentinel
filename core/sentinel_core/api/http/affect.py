"""疑似感情の確認用 API(ADR 0118 の PR1)。

- GET  /v1/affect          今の体の状態(ホルモン7つ・PAD)と気持ち・内面メモ。
                           ?character_id= を省くと今のキャラ
- POST /v1/affect/pulse    ホルモンを手で上げ下げして、動きを確かめる(確認用)
- POST /v1/affect/feel     気持ちを1件、手で起こす(感じやすさと分泌の確認用。PR2)

記憶の窓の「気持ち」タブ(PR6)が使うもの:
- GET  /v1/affect/history  ホルモンの24時間の線、48時間分の気持ち、信頼・親しさの履歴
- POST /v1/affect/undo     判定1件を「間違い」として取り消す(行は残す)
- POST /v1/affect/redo     取り消した判定を元に戻す
- POST /v1/affect/reset    気持ちを初期状態に戻す(設定画面から。confirm に "reset" が要る)
値を直接書き換える API は作らない(気持ちはマスターが作るものではない。ADR 0118 §8)。
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from sentinel_core.api.http.memory import UTF8JSONResponse
from sentinel_core.emotion.body import PULSED
from sentinel_core.emotion.feelings import KINDS

router = APIRouter(default_response_class=UTF8JSONResponse)


def _character(request: Request, character_id: str | None) -> str:
    cid = character_id or request.app.state.characters.active_id
    if not cid:
        raise HTTPException(409, "汎用モード(キャラなし)には疑似感情がありません")
    return str(cid)


def _name(request: Request, cid: str) -> str:
    """内面メモに使う表示名(Pack が無ければ ID のまま)。"""
    pack = request.app.state.characters.get(cid)
    return str(pack.display_name) if pack else cid


@router.get("/affect")
async def get_affect(request: Request, character_id: str | None = None) -> dict[str, Any]:
    cid = _character(request, character_id)
    snap = request.app.state.affect.snapshot(cid, _name(request, cid))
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
    return {"pulse": row, "affect": engine.snapshot(cid, _name(request, cid))}


class FeelIn(BaseModel):
    kind: str
    # きっかけの強さ(感じやすさを掛ける前)
    strength: float = Field(ge=0, le=1)
    target: str | None = "マスター"
    reason: str = "確認用に手で起こした"
    character_id: str | None = None


@router.post("/affect/feel")
async def post_feel(request: Request, body: FeelIn) -> dict[str, Any]:
    if body.kind not in KINDS:
        raise HTTPException(422, f"kind は {', '.join(KINDS)} のどれか")
    cid = _character(request, body.character_id)
    engine = request.app.state.affect
    row = engine.feel(cid, body.kind, body.strength, target=body.target, reason=body.reason)
    if row is None:
        raise HTTPException(404, f"疑似感情がありません(無効、または Pack が無い): {cid}")
    return {"feeling": row, "affect": engine.snapshot(cid, _name(request, cid))}


@router.get("/affect/history")
async def get_history(
    request: Request, character_id: str | None = None, hours: int = 24
) -> dict[str, Any]:
    cid = _character(request, character_id)
    # 線は 15 分ごと。長くても 2 日分まで(計算は読むたびに行うので、点を増やしすぎない)
    data = request.app.state.affect.history(cid, hours=max(1, min(48, hours)))
    if data is None:
        raise HTTPException(404, f"疑似感情がありません(無効、または Pack が無い): {cid}")
    return dict(data)


class JudgementIn(BaseModel):
    # feeling = 気持ち1件(出したホルモンごと)、relation = 信頼・親しさの変化1件
    target: Literal["feeling", "relation"]
    id: str
    character_id: str | None = None


def _flip(request: Request, body: JudgementIn, undo: bool) -> dict[str, Any]:
    cid = _character(request, body.character_id)
    engine = request.app.state.affect
    if not engine.active(cid):
        raise HTTPException(404, f"疑似感情がありません(無効、または Pack が無い): {cid}")
    try:
        done = (engine.undo if undo else engine.redo)(cid, body.target, body.id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    # 取り消すと気分も変わるので、アバターへすぐ知らせる
    ticker = getattr(request.app.state, "mood", None)
    if ticker is not None:
        ticker.kick()
    return dict(done)


@router.post("/affect/undo")
async def post_undo(request: Request, body: JudgementIn) -> dict[str, Any]:
    return _flip(request, body, undo=True)


@router.post("/affect/redo")
async def post_redo(request: Request, body: JudgementIn) -> dict[str, Any]:
    return _flip(request, body, undo=False)


class ResetIn(BaseModel):
    # 押し間違いを防ぐため、"reset" と書いたときだけ初期化する
    confirm: str
    character_id: str | None = None


@router.post("/affect/reset")
async def post_reset(request: Request, body: ResetIn) -> dict[str, Any]:
    if body.confirm != "reset":
        raise HTTPException(422, 'confirm に "reset" を入れてください')
    cid = _character(request, body.character_id)
    engine = request.app.state.affect
    if not engine.active(cid):
        raise HTTPException(404, f"疑似感情がありません(無効、または Pack が無い): {cid}")
    done = engine.reset(cid)
    ticker = getattr(request.app.state, "mood", None)
    if ticker is not None:
        ticker.kick()
    return dict(done)
