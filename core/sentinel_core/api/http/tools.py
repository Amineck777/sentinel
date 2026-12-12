"""道具の設定の窓口(ADR 0123)。画面の「歯車 → 道具」から使う。

- GET /v1/tools/files   触ってよいフォルダの一覧(と、既定のフォルダ・歯車で決めたか)
- PUT /v1/tools/files   一覧を決め直す。{"roots": ["フォルダの絶対パス", ...]}。
                        空の一覧なら既定(ドキュメント\\エヴァ)に戻す
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from sentinel_core.tools.files.roots import FileRoots

router = APIRouter()


def _files_status(roots: FileRoots) -> dict[str, Any]:
    return {
        # 画面に出すだけなので、既定のフォルダはまだ作らない(作るのは道具を初めて使うとき)
        "roots": [str(p) for p in roots.roots(create_default=False)] or [str(roots.default)],
        "default": str(roots.default),
        "custom": roots.custom(),
    }


@router.get("/tools/files")
async def get_files(request: Request) -> dict[str, Any]:
    return _files_status(request.app.state.file_roots)


class FilesPut(BaseModel):
    roots: list[str]


@router.put("/tools/files")
async def put_files(body: FilesPut, request: Request) -> dict[str, Any]:
    roots: FileRoots = request.app.state.file_roots
    try:
        if body.roots:
            roots.set_roots(body.roots)
        elif request.app.state.store.get_state("tools.files.roots") is not None:
            request.app.state.store.set_state("tools.files.roots", "")  # 既定に戻す
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return _files_status(roots)
