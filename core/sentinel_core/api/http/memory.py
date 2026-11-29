"""長期記憶の確認用 API(ADR 0116 の PR2)。

記憶を直す・忘れる・元に戻すのは記憶の窓(api/http/memory_window.py)。ここは中身を確かめる確認用。
- GET  /v1/memory/facts     有効な事実(?all=true で置き換え済み・忘れたものも)
- GET  /v1/memory/episodes  出来事(?character_id=eva でそのキャラの分だけ)
- GET  /v1/memory/jobs      記憶づくりの記録(新しい順)
- GET  /v1/memory/search    キーワード検索(?q=...&character_id=...)
- GET  /v1/memory/recall    チャットで思い出す中身(?q=今の一言)。system に足す文と、検索の内訳
- POST /v1/memory/extract   区切りを待たずに、今すぐ記憶を作る
- POST /v1/memory/rebuild?confirm=yes  記憶(出来事・事実)を消して、原文から作り直す
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse


class UTF8JSONResponse(JSONResponse):
    """文字コード(utf-8)を明記した JSON 応答。

    Windows PowerShell 5.1 の Invoke-RestMethod は、charset が書かれていない応答を
    ISO-8859-1 として読むため、日本語が文字化けする。確認用 API は PowerShell から
    読む前提なので、ここだけ明記する。
    """

    media_type = "application/json; charset=utf-8"


router = APIRouter(default_response_class=UTF8JSONResponse)


@router.get("/memory/facts")
async def list_facts(request: Request, all: bool = False) -> dict[str, Any]:
    return {"facts": request.app.state.longterm.list_facts(include_inactive=all)}


@router.get("/memory/episodes")
async def list_episodes(request: Request, character_id: str | None = None) -> dict[str, Any]:
    lt = request.app.state.longterm
    if character_id is None:
        return {"episodes": lt.list_episodes()}
    # "none" は汎用モード(キャラ ID が無い)の出来事
    cid = None if character_id == "none" else character_id
    return {"episodes": lt.list_episodes(cid, any_character=False)}


@router.get("/memory/jobs")
async def list_jobs(request: Request) -> dict[str, Any]:
    return {"jobs": request.app.state.longterm.list_jobs()}


@router.get("/memory/search")
async def search(request: Request, q: str, character_id: str | None = None) -> dict[str, Any]:
    # character_id を省いたら、今のキャラとして探す(チャットで思い出すときと同じ条件)
    cid = request.app.state.characters.active_id if character_id is None else character_id
    cid = None if cid == "none" else cid
    hits = request.app.state.longterm.search_keyword(q, cid)
    return {"hits": [asdict(h) for h in hits]}


@router.get("/memory/recall")
async def recall(request: Request, q: str = "", character_id: str | None = None) -> dict[str, Any]:
    """q と話しかけたら、何を思い出して system に足すか(返答はしない)。q が空なら挨拶のとき。

    固定枠・想起枠の中身と、キーワード検索・意味の検索それぞれの当たり(距離つき)を返す。
    recall_max_distance などを調整するときに使う。
    """
    state = request.app.state
    cid = state.characters.active_id if character_id is None else character_id
    cid = None if cid == "none" else cid
    # 汎用モード(キャラなし)では事実だけ(チャットと同じ条件)
    has_pack = state.characters.get(cid) is not None if cid else False
    result = await state.recall.recall(q or None, cid, include_episodes=has_pack)
    return {"block": result.block, "ids": result.ids, "debug": result.debug, "trace": result.trace}


@router.post("/memory/extract")
async def extract_now(request: Request) -> dict[str, Any]:
    """今すぐ記憶を作る(終わるまで待って件数を返す)。チャットの生成中は何もしない。"""
    return {"result": await request.app.state.memory.run_pending()}


@router.post("/memory/rebuild")
async def rebuild(request: Request, confirm: str = "") -> dict[str, Any]:
    """記憶を消して、原文から作り直す(記憶づくりの指示を直したとき用)。原文は消さない。

    取り違えて呼ばないよう、confirm=yes が無ければ断る。作り直しは終わるまで待つ。
    """
    if confirm != "yes":
        raise HTTPException(400, "記憶を消して作り直すには ?confirm=yes を付けてください")
    memory = request.app.state.memory
    memory.on_user_activity()  # 動いている記憶づくりを止めてから消す
    deleted = request.app.state.longterm.reset_derived()
    return {"deleted": deleted, "result": await memory.run_pending()}
