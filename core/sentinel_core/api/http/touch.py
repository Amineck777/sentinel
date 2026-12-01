"""触れ合いの API(アバターに触れる機能。設計 v0.1・ADR 0120)。

- POST /v1/touch  アバターのどこを・どう触ったかを受け取り、セリフと表情を返す。
  声がオンなら読み上げも始める(audio_chunk が WS で届く)。
  アバター窓はコアへの接続権限を持たないので、チャット窓が取り次いで呼ぶ(ADR 0114)。
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from sentinel_core.touch.service import Touch, TouchService

router = APIRouter()

Part = Literal[
    "head", "hair", "face", "shoulder", "arm", "hand", "chest", "belly", "hip", "leg", "body"
]


class TouchIn(BaseModel):
    part: Part
    gesture: Literal["tap", "stroke", "hold"]
    strokes: int = Field(default=0, ge=0, le=10_000)
    held_ms: int = Field(default=0, ge=0, le=3_600_000)
    woke: bool = False  # 居眠り中に触れて起こしたか
    speaking: bool = False  # アバターが話している・返事を待っている最中か(セリフで遮らない)
    # 歯車の設定(チャット窓が今の値を付けて送る)
    voice: bool = True  # セリフを読み上げるか
    llm: bool = True  # ときどき LLM の一言を使うか
    session_id: str | None = None  # 読み上げの音声をどの会話の画面へ届けるか


@router.post("/touch")
async def post_touch(request: Request, body: TouchIn) -> dict[str, Any]:
    touch = Touch(
        part=body.part,
        gesture=body.gesture,
        strokes=body.strokes,
        held_ms=body.held_ms,
        woke=body.woke,
        speaking=body.speaking,
        voice=body.voice,
        llm=body.llm,
    )
    service: TouchService = request.app.state.touch
    return service.handle(touch, body.session_id).to_json()
