"""ネット検索の設定とツールの一覧(ADR 0119)。画面の「歯車 → 調べもの」から使う。

- GET   /v1/search  今の設定(モード・エンジン・Tavily のキーがあるか)。キーそのものは返さない
- PATCH /v1/search  モード・エンジン・Tavily のキーを変える
- GET   /v1/search/usage  今月の検索の回数(このパソコンの記録)と、Tavily の使用量(キーがあるとき)
- GET   /v1/tools   登録してあるツールの宣言(仕様 §7)
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from sentinel_core.secret_store import SecretStoreError
from sentinel_core.tools.web.providers import SearchError, make_provider, tavily_usage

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
    if body.tavily_key or body.clear_tavily_key:
        request.app.state.tavily_usage_cache = None  # キーが変わったら、使用量も聞き直す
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


# Tavily の使用量を聞き直すまでの秒数。画面を開くたびに問い合わせて 429 にならないように
_USAGE_CACHE_SEC = 60


@router.get("/search/usage")
async def search_usage(request: Request, refresh: bool = False) -> dict[str, Any]:
    """今月の検索の回数。Tavily の無料枠(月 1,000 回)を超えないように見るためのもの。

    - local: このパソコンの記録(tool_calls)を今月の 1 日 0 時(このパソコンの時刻)から数えたもの。
      エンジンごと・結果ごと(ok / error)。キーが無くても、ネットにつながらなくても出せる
    - tavily: Tavily 自身の数え(請求期間ごと。キーがあるときだけ)。こちらが正
    - tavily_error: Tavily に聞けなかった理由(キーが違う・つながらない など)
    """
    state = request.app.state
    now = datetime.now().astimezone()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    since = month_start.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    result: dict[str, Any] = {
        "month": f"{now:%Y-%m}",
        "local": state.store.search_counts_since(since),
        "tavily": None,
        "tavily_error": None,
    }
    key = state.search_settings.tavily_key()
    if not key:
        return result
    cache = getattr(state, "tavily_usage_cache", None)
    if cache and not refresh and time.monotonic() - cache[0] < _USAGE_CACHE_SEC:
        result["tavily"] = cache[1]
        return result
    try:
        usage = await tavily_usage(key, transport=getattr(state, "tavily_transport", None))
    except SearchError as e:
        result["tavily_error"] = str(e)
        return result
    state.tavily_usage_cache = (time.monotonic(), usage)
    result["tavily"] = usage
    return result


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
