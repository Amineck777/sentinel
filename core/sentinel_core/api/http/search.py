"""ネット検索の設定とツールの一覧(ADR 0119)。画面の「歯車 → 調べもの」から使う。

- GET   /v1/search  今の設定(モード・エンジン・Tavily のキーがあるか)。キーそのものは返さない
- PATCH /v1/search  モード・エンジン・Tavily のキーを変える
- GET   /v1/tools   登録してあるツールの宣言(仕様 §7)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from sentinel_core.secret_store import SecretStoreError
from sentinel_core.tools.web.providers import make_provider

router = APIRouter()


@router.get("/search")
async def get_search(request: Request) -> dict[str, Any]:
    status: dict[str, Any] = request.app.state.search_settings.status()
    return status


class SearchPatch(BaseModel):
    mode: str | None = None  # off / on_request / auto
    engine: str | None = None  # ddgs / tavily
    tavily_key: str | None = None  # 新しいキー(空文字は無視。消すときは clear_tavily_key)
    clear_tavily_key: bool = False


@router.patch("/search")
async def patch_search(body: SearchPatch, request: Request) -> dict[str, Any]:
    settings = request.app.state.search_settings
    try:
        if body.mode is not None:
            settings.set_mode(body.mode)
        if body.engine is not None:
            settings.set_engine(body.engine)
        if body.clear_tavily_key:
            settings.set_tavily_key(None)
        elif body.tavily_key and body.tavily_key.strip():
            settings.set_tavily_key(body.tavily_key)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except SecretStoreError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    if body.engine is not None or body.tavily_key or body.clear_tavily_key:
        await _rebuild_provider(request)
    status: dict[str, Any] = settings.status()
    return status


async def _rebuild_provider(request: Request) -> None:
    """エンジンやキーが変わったので、検索エンジンを作り直して差し替える。

    テストなどで検索エンジンを外から渡したアプリ(search_provider_fixed)では差し替えない。
    """
    state = request.app.state
    if getattr(state, "search_provider_fixed", False):
        return
    settings = state.search_settings
    old = state.search_tool.replace_provider(
        make_provider(settings.provider_config(), settings.tavily_key())
    )
    await old.aclose()


@router.get("/tools")
async def list_tools(request: Request) -> dict[str, Any]:
    return {
        "tools": [
            {
                "id": s.id,
                "description": s.description,
                "parameters": s.parameters,
                "risk": str(s.risk),
                "network": s.network,
            }
            for s in request.app.state.tools.specs()
        ]
    }
