"""承認ゲートの窓口(ADR 0123。仕様 §7 の POST /v1/approvals/{id})。

- GET  /v1/approvals          いま待っている承認(無ければ pending: null)と、最近の記録
- POST /v1/approvals/{id}     承認への答え。{"decision": "approve"|"decline", "args_hash": "...",
                              "scope": "once"|"session", "via": "button"|"text"}

画面(アバター窓・チャット窓)は WS の `approval_required` でカードを出し、ボタンでここを呼ぶ。
画面を開き直したときは GET で待ちを取り直す(WS の知らせを取りこぼしても答えられるように)。
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from sentinel_core.tools.approval import ApprovalError, ApprovalGate

router = APIRouter()


@router.get("/approvals")
async def get_approvals(request: Request, limit: int = 20) -> dict[str, Any]:
    gate: ApprovalGate = request.app.state.approvals
    p = gate.pending()
    recent = request.app.state.store.recent_approvals(max(1, min(limit, 200)))
    return {"pending": p.event() if p else None, "recent": recent}


class ApprovalAnswer(BaseModel):
    decision: Literal["approve", "decline"]
    # 許可するときは、カードで受け取った args_hash をそのまま返す(中身のすり替えを防ぐ)
    args_hash: str | None = None
    scope: Literal["once", "session"] = "once"
    via: Literal["button", "text"] = "button"


@router.post("/approvals/{approval_id}")
async def answer_approval(
    approval_id: str, body: ApprovalAnswer, request: Request
) -> dict[str, Any]:
    gate: ApprovalGate = request.app.state.approvals
    try:
        decision = await gate.decide(
            approval_id,
            approve=body.decision == "approve",
            given_hash=body.args_hash,
            scope=body.scope,
            via=body.via,
        )
    except ApprovalError as e:
        # 待ちが無い・中身が違う・文字では許可できない。どれも「やり直して」の 409
        raise HTTPException(status_code=409, detail=str(e)) from e
    return {"approval_id": approval_id, "decision": str(decision)}
