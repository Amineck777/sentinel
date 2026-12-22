"""夜の振り返りの窓口(ADR 0129)。

記憶の窓(「〇〇の様子」と「確認待ち」)と、歯車の「夜の振り返り」から使う。

- GET    /v1/reflection                      今の様子・設定・最近の回
- PATCH  /v1/reflection/settings             歯車の設定(enabled / notes / lora / export_dir)
- POST   /v1/reflection/run                  「今すぐ振り返る」(条件を見ずに始め、終わりを待たない)
- GET    /v1/reflection/runs/{id}            1回分の記録
- GET    /v1/reflection/notes                申し送りの一覧(使用中・期限切れ・不採用)
- DELETE /v1/reflection/notes/{id}           申し送りを外す
- GET    /v1/reflection/proposals            人格の文の手直しの提案
- POST   /v1/reflection/proposals/{id}       提案を決める(accept / reject / hold。文は書き換えない)
- GET    /v1/reflection/candidates           学習データの候補(名前を伏せた見本つき)
- POST   /v1/reflection/candidates/{id}      候補を決める(accept / reject。直した会話も受け取る)
- POST   /v1/reflection/candidates/export    採用した候補を JSONL に書き出す
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from sentinel_core.reflection import lora
from sentinel_core.reflection.service import ReflectionService, local_now

router = APIRouter()


def _service(request: Request) -> ReflectionService:
    return request.app.state.reflection  # type: ignore[no-any-return]


@router.get("/reflection")
async def get_reflection(request: Request) -> dict[str, Any]:
    service = _service(request)
    return {
        "status": service.status(),
        "settings": service.settings.to_json(),
        "runs": [r.to_json() for r in service.runs.recent(None, 14)],
    }


@router.patch("/reflection/settings")
async def patch_settings(request: Request, body: dict[str, Any]) -> dict[str, Any]:
    service = _service(request)
    try:
        service.settings.update(body)
    except (ValueError, TypeError) as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return service.settings.to_json()


@router.post("/reflection/run")
async def post_run(request: Request) -> dict[str, Any]:
    """今すぐ振り返る。数分〜数十分かかるので、裏で始めてすぐ返す(進み具合は WS reflection)。"""
    service = _service(request)
    if service.running:
        return {"started": False, "reason": "running"}
    task = asyncio.get_running_loop().create_task(service.run("manual"))
    # 作ったタスクを持っておく(参照が切れると途中で消されることがあるため)
    request.app.state.reflection_tasks.add(task)
    task.add_done_callback(request.app.state.reflection_tasks.discard)
    # すぐ断られる場合(キャラがいない・返事の途中)は、その理由を返す
    with contextlib.suppress(asyncio.TimeoutError):
        done = await asyncio.wait_for(asyncio.shield(task), 0.05)
        if done.get("status") == "skipped":
            return {"started": False, "reason": done.get("reason")}
    return {"started": True}


@router.get("/reflection/runs/{run_id}")
async def get_run(request: Request, run_id: str) -> dict[str, Any]:
    run = _service(request).runs.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="その振り返りの記録はありません")
    return run.to_json()


@router.get("/reflection/notes")
async def get_notes(request: Request) -> dict[str, Any]:
    service = _service(request)
    return {"notes": [n.to_json() for n in service.notes.listing()]}


@router.delete("/reflection/notes/{note_id}")
async def delete_note(request: Request, note_id: str) -> dict[str, bool]:
    if not _service(request).notes.remove(note_id, local_now()):
        raise HTTPException(status_code=404, detail="その申し送りはありません")
    return {"ok": True}


@router.get("/reflection/proposals")
async def get_proposals(request: Request) -> dict[str, Any]:
    return {"proposals": _service(request).notes.proposals()}


class DecideIn(BaseModel):
    action: Literal["accept", "reject", "hold"]


@router.post("/reflection/proposals/{proposal_id}")
async def post_proposal(request: Request, proposal_id: str, body: DecideIn) -> dict[str, bool]:
    if not _service(request).notes.decide(proposal_id, body.action, local_now()):
        raise HTTPException(status_code=404, detail="その提案はありません")
    return {"ok": True}


@router.get("/reflection/candidates")
async def get_candidates(request: Request, status: str = "pending") -> dict[str, Any]:
    service = _service(request)
    rows = service.candidates.listing(None if status == "all" else status)
    names = lora.known_names(request.app.state.store.path)
    out = []
    for r in rows:
        # 書き出すときと同じように名前を伏せた見本を添える(何が伏せられるか採用前に見せる)
        masked, hits = lora.mask(r["messages"], names)
        out.append({**r, "masked_messages": masked, "masked_names": hits})
    return {"candidates": out, "counts": service.candidates.counts()}


class CandidateIn(BaseModel):
    action: Literal["accept", "reject"]
    messages: list[dict[str, str]] | None = None  # 直してから採用するとき、直した会話


@router.post("/reflection/candidates/export")
async def post_export(request: Request) -> dict[str, Any]:
    service = _service(request)
    try:
        names = lora.known_names(request.app.state.store.path)
        return service.candidates.export(service.settings.export_dir(), local_now(), names)
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"書き出せませんでした: {e}") from e


@router.post("/reflection/candidates/{candidate_id}")
async def post_candidate(request: Request, candidate_id: str, body: CandidateIn) -> dict[str, bool]:
    try:
        ok = _service(request).candidates.decide(
            candidate_id, body.action, local_now(), messages=body.messages
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    if not ok:
        raise HTTPException(status_code=404, detail="その候補はありません")
    return {"ok": True}
