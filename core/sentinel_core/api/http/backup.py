"""記憶のバックアップの窓口(ADR 0131)。歯車「バックアップ」とチャット窓の知らせから使う。

- GET    /v1/backup             設定・前回の結果・戻す予約・注意
- PATCH  /v1/backup/settings    歯車の設定(dir / auto / extra_dirs / offsite / offsite_dir)
- POST   /v1/backup             今すぐ取る(終わるまで待つ。ふつう数秒)
- POST   /v1/backup/passphrase  外へのコピーの合言葉({"passphrase": …}。null なら消す)
- POST   /v1/backup/offsite     今すぐ取って、PC の外にも暗号化して置く
- GET    /v1/backup/list        置き場所にあるバックアップ(新しい順)
- POST   /v1/backup/restore     戻す予約({"name": …} か {"undo": true})。入れ替わるのは次の起動
- DELETE /v1/backup/restore     予約の取り消し
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from sentinel_core.backup import BackupError, BackupService
from sentinel_core.secret_store import SecretStoreError

router = APIRouter()


class RestoreBody(BaseModel):
    name: str = ""
    undo: bool = False


class PassphraseBody(BaseModel):
    passphrase: str | None


def _service(request: Request) -> BackupService:
    return request.app.state.backup  # type: ignore[no-any-return]


@router.get("/backup")
async def get_backup(request: Request) -> dict[str, Any]:
    return await _service(request).info()


@router.patch("/backup/settings")
async def patch_backup(request: Request, body: dict[str, Any]) -> dict[str, Any]:
    service = _service(request)
    try:
        service.update(body)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return await service.info()


@router.post("/backup")
async def post_backup(request: Request) -> dict[str, Any]:
    try:
        return await _service(request).run()
    except BackupError as e:
        # 409: 頼みは正しいが、置き場所や記憶の側の都合でできない
        raise HTTPException(status_code=409, detail=str(e)) from e


@router.post("/backup/passphrase")
async def post_passphrase(request: Request, body: PassphraseBody) -> dict[str, Any]:
    service = _service(request)
    try:
        service.set_passphrase(body.passphrase)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except SecretStoreError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return await service.info()


@router.post("/backup/offsite")
async def post_offsite(request: Request) -> dict[str, Any]:
    try:
        return await _service(request).run_offsite()
    except BackupError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@router.get("/backup/list")
async def list_backups(request: Request) -> dict[str, Any]:
    return {"items": await _service(request).items()}


@router.post("/backup/restore")
async def post_restore(request: Request, body: RestoreBody) -> dict[str, Any]:
    service = _service(request)
    try:
        await (service.schedule_undo() if body.undo else service.schedule(body.name))
    except BackupError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return await service.info()


@router.delete("/backup/restore")
async def delete_restore(request: Request) -> dict[str, Any]:
    service = _service(request)
    await service.cancel_restore()
    return await service.info()
