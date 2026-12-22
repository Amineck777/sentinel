"""記憶を Markdown のフォルダへ書き出す窓口。歯車「記憶と知識」と、記憶の窓のボタンから使う。

- GET    /v1/memory/export            設定・場所の注意・前回の結果
- PATCH  /v1/memory/export/settings   歯車の設定(dir / nightly)
- POST   /v1/memory/export            今すぐ書き出す(終わるまで待つ。ふつう数秒)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from sentinel_core.memory.export import ExportError, MemoryExporter

router = APIRouter()


def _exporter(request: Request) -> MemoryExporter:
    return request.app.state.memory_export  # type: ignore[no-any-return]


@router.get("/memory/export")
async def get_export(request: Request) -> dict[str, Any]:
    return _exporter(request).settings.to_json()


@router.patch("/memory/export/settings")
async def patch_export(request: Request, body: dict[str, Any]) -> dict[str, Any]:
    settings = _exporter(request).settings
    try:
        settings.update(body)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return settings.to_json()


@router.post("/memory/export")
async def post_export(request: Request) -> dict[str, Any]:
    try:
        return await _exporter(request).run()
    except ExportError as e:
        # 409: 頼みは正しいが、フォルダの側の都合で書けない
        raise HTTPException(status_code=409, detail=str(e)) from e
