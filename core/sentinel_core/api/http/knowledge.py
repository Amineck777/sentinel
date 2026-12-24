"""手元の資料(知識)の窓口。歯車「記憶と知識」と、記憶の窓の「知識」タブから使う。

- GET    /v1/knowledge            設定・件数・読み直し中か・前回の結果
- PATCH  /v1/knowledge/settings   歯車の設定(roots / mode)。フォルダが変わったら裏で読み直す
- POST   /v1/knowledge/refresh    今すぐ読み直す(裏で始めて、すぐ返る)
- GET    /v1/knowledge/docs       読み込んだファイルの一覧
- GET    /v1/knowledge/docs/{id}  ファイル1つの塊と、使った返事
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from sentinel_core.knowledge import KnowledgeService

router = APIRouter()


def _service(request: Request) -> KnowledgeService:
    return request.app.state.knowledge  # type: ignore[no-any-return]


@router.get("/knowledge")
async def get_knowledge(request: Request) -> dict[str, Any]:
    return _service(request).status()


@router.patch("/knowledge/settings")
async def patch_knowledge(request: Request, body: dict[str, Any]) -> dict[str, Any]:
    service = _service(request)
    try:
        if service.settings.update(body):
            service.refresh_soon()
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    # 読み直しは次の合間に始まる。画面が「読んでいます」を出せるよう、始まってから返す
    await asyncio.sleep(0)
    return service.status()


@router.post("/knowledge/refresh")
async def post_refresh(request: Request) -> dict[str, Any]:
    service = _service(request)
    service.refresh_soon()
    await asyncio.sleep(0)
    return service.status()


@router.get("/knowledge/docs")
async def get_docs(request: Request) -> dict[str, Any]:
    return {"docs": await asyncio.to_thread(_service(request).store.list_docs)}


@router.get("/knowledge/docs/{doc_id}")
async def get_doc(request: Request, doc_id: str) -> dict[str, Any]:
    doc = await asyncio.to_thread(_service(request).store.doc, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="その資料は見つかりません")
    return doc
