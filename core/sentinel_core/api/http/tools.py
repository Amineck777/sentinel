"""道具の設定の窓口(ADR 0123)。画面の「歯車 → 道具」から使う。

- GET /v1/tools/settings          道具ごとのオン・オフと承認の段階(ネット検索は「調べもの」側)
- PUT /v1/tools/settings/{id}     {"enabled": bool?, "level": "always|session|never"?}
- GET /v1/tools/files             触ってよいフォルダの一覧(と、既定のフォルダ・歯車で決めたか)
- PUT /v1/tools/files             一覧を決め直す。{"roots": ["フォルダの絶対パス", ...]}。
                                  空の一覧なら既定(ドキュメント\\エヴァ)に戻す
- GET/PUT /v1/tools/apps          開いてよいアプリ。{"apps": [{"name": ..., "path": ...}]}
- GET /v1/tools/timers            動いているタイマー
- DELETE /v1/tools/timers/{id}    タイマーを止める
- GET /v1/tools/history           最近の道具の実行と承認(新しい順)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from sentinel_core.tools.apps import AppEntry, AppList
from sentinel_core.tools.base import ApprovalLevel, Risk, ToolSpec, effective_level
from sentinel_core.tools.files.roots import FileRoots
from sentinel_core.tools.registry import ToolRegistry
from sentinel_core.tools.system import TimerManager

router = APIRouter()

# 歯車の「道具」に出さない道具(ネット検索は歯車の「調べもの」で切り替える)
_HIDDEN_PREFIXES = ("web.",)
_ALL_LEVELS = [str(v) for v in ApprovalLevel]


def _levels(spec: ToolSpec) -> list[str]:
    """歯車で選べる段階。読むだけは選べない(聞かない)。消す・外へ送るは「毎回」だけ。"""
    if spec.risk == Risk.READ:
        return []
    return [lv for lv in _ALL_LEVELS if effective_level(spec.risk, ApprovalLevel(lv)) == lv]


def _tool_view(registry: ToolRegistry, spec: ToolSpec) -> dict[str, Any]:
    level = registry.policy.level(spec)
    return {
        "id": spec.id,
        "description": spec.description,
        "risk": str(spec.risk),
        "network": spec.network,
        "enabled": registry.policy.enabled(spec),
        # 実際に効く段階(床より下は床に直したもの)。読むだけは null
        "level": str(effective_level(spec.risk, level)) if spec.risk != Risk.READ else None,
        "default_level": str(spec.approval) if spec.risk != Risk.READ else None,
        "levels": _levels(spec),
    }


def _visible(registry: ToolRegistry) -> list[ToolSpec]:
    return [s for s in registry.specs() if not s.id.startswith(_HIDDEN_PREFIXES)]


@router.get("/tools/settings")
async def get_settings(request: Request) -> dict[str, Any]:
    registry: ToolRegistry = request.app.state.tools
    return {"tools": [_tool_view(registry, s) for s in _visible(registry)]}


class ToolPut(BaseModel):
    enabled: bool | None = None
    level: str | None = None


@router.put("/tools/settings/{tool_id}")
async def put_setting(tool_id: str, body: ToolPut, request: Request) -> dict[str, Any]:
    registry: ToolRegistry = request.app.state.tools
    spec = next((s for s in _visible(registry) if s.id == tool_id), None)
    if spec is None:
        raise HTTPException(status_code=404, detail=f"道具 {tool_id} はありません")
    if body.level is not None:
        if body.level not in _levels(spec):
            raise HTTPException(status_code=422, detail="この道具では選べない段階です")
        registry.policy.set_level(spec.id, body.level)
    if body.enabled is not None:
        registry.policy.set_enabled(spec.id, body.enabled)
    return _tool_view(registry, spec)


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


class AppIn(BaseModel):
    name: str
    path: str


class AppsPut(BaseModel):
    apps: list[AppIn]


def _apps_view(apps: AppList) -> dict[str, Any]:
    return {"apps": [{"name": a.name, "path": a.path} for a in apps.items()]}


@router.get("/tools/apps")
async def get_apps(request: Request) -> dict[str, Any]:
    return _apps_view(request.app.state.apps)


@router.put("/tools/apps")
async def put_apps(body: AppsPut, request: Request) -> dict[str, Any]:
    apps: AppList = request.app.state.apps
    try:
        apps.set_items([AppEntry(a.name, a.path) for a in body.apps])
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return _apps_view(apps)


@router.get("/tools/timers")
async def get_timers(request: Request) -> dict[str, Any]:
    timers: TimerManager = request.app.state.timers
    return {"timers": timers.list()}


@router.delete("/tools/timers/{timer_id}")
async def delete_timer(timer_id: str, request: Request) -> dict[str, Any]:
    timers: TimerManager = request.app.state.timers
    if not timers.cancel(timer_id):
        raise HTTPException(status_code=404, detail="そのタイマーはもうありません")
    return {"timers": timers.list()}


@router.get("/tools/history")
async def get_history(request: Request, limit: int = 20) -> dict[str, Any]:
    """最近の道具の実行と承認。引数は画面に出すので、長い値は切って返す。"""
    store = request.app.state.store
    limit = max(1, min(limit, 100))

    def short(args: dict[str, Any]) -> dict[str, str]:
        return {k: (str(v) if len(str(v)) <= 120 else str(v)[:119] + "…") for k, v in args.items()}

    calls = [
        {
            "id": c["id"],
            "tool_id": c["tool_id"],
            "arguments": short(c["arguments"]),
            "status": c["status"],
            "error": c["error"],
            "risk": c["risk"],
            "started_at": c["started_at"],
            "approval_id": c.get("approval_id"),
        }
        for c in store.recent_tool_calls(limit)
    ]
    return {"calls": calls, "approvals": store.recent_approvals(limit)}
