"""記憶の窓(一覧・編集・忘れる・完全に削除・元に戻す・不具合の記録)の API。

記憶のグラフ化 設計書 v0.1 の段階1。書き込みはすべて memory/graph/(グラフの係)を通す。
- GET    /v1/memory/items?type=fact|episode|entity&status=active|archived|forgotten|superseded|all
  (entity = 人物・組織・場所・概念・目標。段階3)。並べ替えは &sort=…&order=desc|asc
  (使える項目は memory/graph/views.py の SORTS)
- GET    /v1/memory/items/{type}/{id}            詳細(中身・つながり・変更の記録・移り変わり)
- PATCH  /v1/memory/items/{type}/{id}            直す(文・分類・重要度・期限・固定・いつから。
                                                 ものは名前・種類・別名)。changed=true で
                                                 「状況が変わった」(古い版はその日まで正しかった。段階6)
- POST   /v1/memory/items/{type}/{id}/forget     忘れる(思い出さないだけ。行も原文も残る)
- POST   /v1/memory/items/{type}/{id}/restore    思い出す(忘れた・しまったものを戻す)
- POST   /v1/memory/items/{type}/{id}/archive    しまう(事実・出来事。段階5)
- POST   /v1/memory/items/{type}/{id}/confirm    「合っている」と確かめる
- GET    /v1/memory/items/{type}/{id}/purge      完全に削除すると何が消えるか
- DELETE /v1/memory/items/{type}/{id}?confirm=yes 完全に削除(取り消せない)
- POST   /v1/memory/edges/{id}/confirm          AI が推測した関係を「合っている」と確かめる(段階3)
- POST   /v1/memory/edges/{id}/reject           推測した関係を「違う」と却下する(二度と推測しない)
- GET    /v1/memory/changes                      最近の変更(操作ごと)
- POST   /v1/memory/changes/{batch_id}/undo      その操作を取り消す
- GET    /v1/problems                            不具合の記録(エラーの返答・失敗した記憶づくり)
- GET    /v1/graph?status=active|all&limit=2000  グラフの点と線(段階2)と話題のまとまり(段階5)
- GET    /v1/memory/turns?limit=50               参照履歴: 最近の返答と、思い出した記憶の数(段階4)
- GET    /v1/memory/turns/{turn_id}              返答1回で思い出した記憶と、その道すじ
- GET    /v1/memory/proposals?which=open|decided|all  整理係の提案(段階5)
- POST   /v1/memory/proposals/{id}/decide        提案を決める {action: keep_a|keep_b|reject|hold}
                                                 (食い違いは changed も。関係の見直しは
                                                 confirm|remove|reject|hold)
- POST   /v1/memory/proposals/{id}/reopen        決めた提案を未決に戻す(承認なら変更も取り消す)
- GET    /v1/memory/organize                     整理係の最近の記録と、動いているか
- POST   /v1/memory/organize                     今すぐ整理する(終わるまで待つ。数分かかることも)
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from sentinel_core.api.http.memory import UTF8JSONResponse
from sentinel_core.backup import BackupError
from sentinel_core.memory.graph import (
    ENTITY_KINDS,
    ConflictError,
    GraphError,
    MemoryGraph,
    NotFoundError,
    normalize_when,
)
from sentinel_core.memory.longterm import FACT_CATEGORIES

router = APIRouter(default_response_class=UTF8JSONResponse)

# 画面から入れられる文の長さの上限(記憶はプロンプトに入るので、長すぎると枠を食う)
MAX_TEXT = 400
# ものの名前と別名の長さ・数の上限
MAX_NAME = 40
MAX_ALIASES = 10


class EditBody(BaseModel):
    """直す項目だけを送る(送らなかった項目は変えない)。expires_at / valid_from は null で消す。

    changed は直す項目ではなく、文を直した理由(true = 状況が変わった。段階6)。
    """

    content: str | None = Field(default=None, max_length=MAX_TEXT)
    summary: str | None = Field(default=None, max_length=MAX_TEXT * 2)
    category: str | None = None
    importance: float | None = Field(default=None, ge=0.0, le=1.0)
    expires_at: str | None = None
    pinned: bool | None = None
    # いつから正しいか("2020" / "2020-05" / "2020-05-03")。未来の日付は受け付けない
    valid_from: str | None = None
    changed: bool = False
    # もの(人物・概念など)だけ
    label: str | None = Field(default=None, max_length=MAX_NAME)
    kind: str | None = None
    aliases: list[str] | None = Field(default=None, max_length=MAX_ALIASES)

    @field_validator("label")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("名前を空にはできません")
        return None if v is None else v.strip()

    @field_validator("kind")
    @classmethod
    def _known_kind(cls, v: str | None) -> str | None:
        if v is not None and v not in ENTITY_KINDS:
            raise ValueError(f"種類は {', '.join(ENTITY_KINDS)} のどれかです")
        return v

    @field_validator("aliases")
    @classmethod
    def _short_aliases(cls, v: list[str] | None) -> list[str] | None:
        if v is not None and any(len(a.strip()) > MAX_NAME for a in v):
            raise ValueError(f"別名は {MAX_NAME} 文字までです")
        return v

    @field_validator("content", "summary")
    @classmethod
    def _not_blank(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("空の文にはできません。消したいときは「忘れる」を使ってください")
        return None if v is None else v.strip()

    @field_validator("category")
    @classmethod
    def _known_category(cls, v: str | None) -> str | None:
        if v is not None and v not in FACT_CATEGORIES:
            raise ValueError(f"分類は {', '.join(FACT_CATEGORIES)} のどれかです")
        return v

    @field_validator("expires_at")
    @classmethod
    def _iso_date(cls, v: str | None) -> str | None:
        if v:
            date.fromisoformat(v)  # 2026-12-01 の形でなければ ValueError
        return v or None

    @field_validator("valid_from")
    @classmethod
    def _when(cls, v: str | None) -> str | None:
        if not v:
            return None
        when = normalize_when(v, date.today())
        if when is None:
            raise ValueError("いつからは 2020 / 2020-05 / 2020-05-03 の形で、今日までの日付です")
        return when


def _graph(request: Request) -> MemoryGraph:
    graph: MemoryGraph = request.app.state.graph
    return graph


def _call(fn: Any, *args: Any, **kw: Any) -> Any:
    """グラフの係の失敗を、画面が読める HTTP のエラーにする。"""
    try:
        return fn(*args, **kw)
    except NotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ConflictError as e:
        raise HTTPException(409, str(e)) from e
    except GraphError as e:
        raise HTTPException(400, str(e)) from e


def _reindex(request: Request) -> None:
    """直した・戻した記憶の埋め込みを裏で作る(すぐ意味の検索で引けるように)。"""
    request.app.state.memory.schedule_index()


@router.get("/memory/items")
async def list_items(
    request: Request,
    type: str = "fact",
    status: str = "active",
    limit: int = 500,
    sort: str | None = None,
    order: Literal["desc", "asc"] = "desc",
) -> dict[str, Any]:
    if status not in ("active", "archived", "forgotten", "superseded", "all"):
        raise HTTPException(400, "status は active / archived / forgotten / superseded / all です")
    items = _call(
        _graph(request).list_items,
        type,
        status,
        max(1, min(limit, 2000)),
        sort=sort,
        desc=order == "desc",
    )
    return {"items": items, "categories": list(FACT_CATEGORIES)}


@router.get("/memory/items/{item_type}/{item_id}")
async def get_item(request: Request, item_type: str, item_id: str) -> dict[str, Any]:
    result: dict[str, Any] = _call(_graph(request).get_item, item_type, item_id)
    return result


@router.patch("/memory/items/{item_type}/{item_id}")
async def edit_item(
    request: Request, item_type: str, item_id: str, body: EditBody
) -> dict[str, Any]:
    changes = body.model_dump(include=body.model_fields_set - {"changed"})
    if "pinned" in changes and changes["pinned"] is not None:
        changes["pinned"] = 1 if changes["pinned"] else 0
    # null を送ってよいのは期限・いつからだけ(消す)。ほかの null は「変えない」とみなす
    changes = {
        k: v for k, v in changes.items() if v is not None or k in ("expires_at", "valid_from")
    }
    if not changes:
        raise HTTPException(400, "直す項目がありません")
    result: dict[str, Any] = _call(
        _graph(request).edit, item_type, item_id, changes, changed=body.changed
    )
    _reindex(request)
    return result


@router.post("/memory/items/{item_type}/{item_id}/forget")
async def forget_item(request: Request, item_type: str, item_id: str) -> dict[str, Any]:
    result: dict[str, Any] = _call(_graph(request).set_status, item_type, item_id, "forgotten")
    return result


@router.post("/memory/items/{item_type}/{item_id}/restore")
async def restore_item(request: Request, item_type: str, item_id: str) -> dict[str, Any]:
    result: dict[str, Any] = _call(_graph(request).set_status, item_type, item_id, "active")
    _reindex(request)
    return result


@router.post("/memory/items/{item_type}/{item_id}/archive")
async def archive_item(request: Request, item_type: str, item_id: str) -> dict[str, Any]:
    result: dict[str, Any] = _call(_graph(request).set_status, item_type, item_id, "archived")
    return result


@router.post("/memory/items/{item_type}/{item_id}/confirm")
async def confirm_item(request: Request, item_type: str, item_id: str) -> dict[str, Any]:
    result: dict[str, Any] = _call(_graph(request).confirm, item_type, item_id)
    return result


@router.get("/memory/items/{item_type}/{item_id}/purge")
async def purge_preview(
    request: Request, item_type: str, item_id: str, with_related: bool = False
) -> dict[str, Any]:
    result: dict[str, Any] = _call(_graph(request).purge_preview, item_type, item_id, with_related)
    return result


@router.delete("/memory/items/{item_type}/{item_id}")
async def purge_item(
    request: Request,
    item_type: str,
    item_id: str,
    confirm: str = "",
    with_related: bool = False,
    old_backups: bool = False,
) -> dict[str, Any]:
    """完全に削除する。取り消せないので、confirm=yes が無ければ断る。

    old_backups なら、新しいバックアップを1つ取ってから、それより古い分も消す(ADR 0131)。
    """
    if confirm != "yes":
        raise HTTPException(400, "完全に削除するには ?confirm=yes を付けてください")
    # 動いている記憶づくりを止める(消している最中の原文から、記憶を作り直さないように)
    request.app.state.memory.on_user_activity()
    result: dict[str, Any] = _call(_graph(request).purge, item_type, item_id, with_related)
    # Markdown に書き出してあれば、そのファイルも消す(消したはずの記憶が読めるまま残らないように)
    await request.app.state.memory_export.after_purge()
    backups: dict[str, Any] | None = None
    if old_backups:
        try:
            backups = await request.app.state.backup.after_purge()
        except BackupError as e:
            # 記憶の削除は済んでいるので失敗にはせず、バックアップに残っていることを伝える
            backups = {"error": str(e)}
    return {"deleted": result, "backups": backups}


@router.post("/memory/edges/{edge_id}/confirm")
async def confirm_edge(request: Request, edge_id: str) -> dict[str, Any]:
    result: dict[str, Any] = _call(_graph(request).judge_edge, edge_id, True)
    return result


@router.post("/memory/edges/{edge_id}/reject")
async def reject_edge(request: Request, edge_id: str) -> dict[str, Any]:
    result: dict[str, Any] = _call(_graph(request).judge_edge, edge_id, False)
    return result


@router.get("/memory/changes")
async def list_changes(
    request: Request, limit: int = 50, actor: str | None = None
) -> dict[str, Any]:
    return {"changes": _graph(request).changes(max(1, min(limit, 500)), actor or None)}


@router.post("/memory/changes/{batch_id}/undo")
async def undo_change(request: Request, batch_id: str) -> dict[str, Any]:
    result: dict[str, Any] = _call(_graph(request).undo, batch_id)
    _reindex(request)
    return result


@router.get("/graph")
async def graph(request: Request, status: str = "active", limit: int = 2000) -> dict[str, Any]:
    """グラフの画面用。重要度の高い順に limit 件までの点と、その点どうしの線。"""
    if status not in ("active", "all"):
        raise HTTPException(400, "status は active か all です")
    result: dict[str, Any] = _graph(request).graph(status, max(1, min(limit, 10000)))
    return result


@router.get("/memory/turns")
async def recall_turns(request: Request, limit: int = 50) -> dict[str, Any]:
    """参照履歴の一覧(新しい順)。"""
    return {"turns": _call(_graph(request).recall_turns, max(1, min(limit, 500)))}


@router.get("/memory/turns/{turn_id}")
async def recall_trace(request: Request, turn_id: str) -> dict[str, Any]:
    """返答1回で、何を・なぜ思い出したか。グラフで光らせる点と線も返す。"""
    result: dict[str, Any] = _call(_graph(request).recall_trace, turn_id)
    return result


class DecideBody(BaseModel):
    action: str


@router.get("/memory/proposals")
async def list_proposals(request: Request, which: str = "open") -> dict[str, Any]:
    return {"proposals": _call(_graph(request).proposals, which)}


@router.post("/memory/proposals/{proposal_id}/decide")
async def decide_proposal(request: Request, proposal_id: str, body: DecideBody) -> dict[str, Any]:
    result: dict[str, Any] = _call(_graph(request).decide_proposal, proposal_id, body.action)
    if result.get("batch_id"):
        _reindex(request)  # まとめたものの名前が変わった(埋め込みを作り直す)
    return result


@router.post("/memory/proposals/{proposal_id}/reopen")
async def reopen_proposal(request: Request, proposal_id: str) -> dict[str, Any]:
    result: dict[str, Any] = _call(_graph(request).reopen_proposal, proposal_id)
    _reindex(request)
    return result


@router.get("/memory/organize")
async def organize_status(request: Request) -> dict[str, Any]:
    org = request.app.state.organizer
    return {"running": org.running, "runs": org.runs()}


@router.post("/memory/organize")
async def organize_now(request: Request) -> dict[str, Any]:
    """今すぐ整理する(前回からの時間に関係なく)。チャットの生成中は何もしない。"""
    result: dict[str, Any] = await request.app.state.organizer.run("manual")
    return result


@router.get("/problems")
async def problems(request: Request, limit: int = 100) -> dict[str, Any]:
    """不具合の記録。アプリのエラーは記憶にしない(2026-11-29 の決定)ので、ここで別に見る。"""
    n = max(1, min(limit, 500))
    return {
        "turns": request.app.state.store.error_turns(n),
        "memory_jobs": request.app.state.longterm.failed_jobs(n),
    }
