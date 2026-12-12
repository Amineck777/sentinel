"""チャットAPI(仕様 §7)。ルーターは受付のみ。生成は agent.service.ChatService の責務。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel

from sentinel_core.tools.approval import ApprovalError, ApprovalGate
from sentinel_core.tools.approval_lines import approval_line, text_answer
from sentinel_core.tools.base import allows_text_answer

router = APIRouter()


class ChatIn(BaseModel):
    content: str
    session_id: str | None = None
    character_id: str | None = None  # 指定時はこのターンから切替
    search: bool = False  # 検索ボタン: このターンは必ずネット検索する(ADR 0119)


class ChatOut(BaseModel):
    session_id: str
    message_id: str
    # 承認への答えとして受け取ったとき(ADR 0123 PR2): approved / declined / button_only。
    # このときは新しいターンを始めないので message_id は空
    approval: str | None = None


@router.post("/chat", response_model=ChatOut)
async def post_chat(body: ChatIn, request: Request) -> ChatOut:
    answered = await _answer_pending_approval(body, request)
    if answered is not None:
        return answered
    sid, mid = request.app.state.chat.start_turn(
        content=body.content,
        session_id=body.session_id,
        character_id=body.character_id,
        search=body.search,
    )
    return ChatOut(session_id=sid, message_id=mid)


async def _answer_pending_approval(body: ChatIn, request: Request) -> ChatOut | None:
    """承認を待っているときの「はい」「やめて」なら、ターンを始めずに承認へ答える。

    承認を待っているターンがまだ終わっていないので、ここで新しいターンを始めると、
    そのターンが終わるまで待たされてしまう(時間切れまで止まる)。だから受付で答える。
    - 書き込みへの「はい」→ 許可。消す・外へ送るへの「はい」→ 許可せず、ボタンを頼むセリフ
    - 「やめて」→ どの道具でも取りやめ
    """
    gate: ApprovalGate = request.app.state.approvals
    p = gate.pending()
    if p is None or body.search:
        return None
    yes = text_answer(body.content)
    if yes is None:
        return None
    sid = p.session_id or body.session_id or ""
    if yes and not allows_text_answer(p.spec.risk):
        registry = request.app.state.characters
        pack = registry.get(registry.active_id)
        line = approval_line(pack.lines if pack else None, "approval_button_only")
        await request.app.state.hub.publish({"type": "notice", "level": "info", "text": line})
        return ChatOut(session_id=sid, message_id="", approval="button_only")
    try:
        decision = await gate.decide(p.id, approve=yes, given_hash=p.args_hash, via="text")
    except ApprovalError:
        return None  # ちょうど閉じた等。ふつうの発言として扱う
    return ChatOut(session_id=sid, message_id="", approval=str(decision))


class GreetIn(BaseModel):
    session_id: str | None = None


class GreetOut(BaseModel):
    session_id: str | None  # 汎用モードでは挨拶しないので None


@router.post("/chat/greet", response_model=GreetOut)
async def post_greet(body: GreetIn, request: Request) -> GreetOut:
    """キャラから先に話しかける(起動時・キャラ切替時に画面が呼ぶ)。"""
    return GreetOut(session_id=request.app.state.chat.start_greeting(body.session_id))


@router.get("/sessions")
async def list_sessions(request: Request) -> dict[str, Any]:
    return {"sessions": request.app.state.store.list_sessions()}
