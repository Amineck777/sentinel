"""音声入力(STT、ADR 0125)の状態と、WAV を1つ文字にする API。

- PR1: 計測とマイクテストの土台として「WAV を送ると文字が返る」
- PR2: マイクを開いて聞く流れ(/stt/listen・stop・cancel)。結果は WS の {"type": "stt"} で届く
- PR4: 歯車「声で話す」の値(/stt/settings)、マイクテスト(listen の send=false)
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from sentinel_core.stt.audio import normalize_gain, read_wav
from sentinel_core.stt.base import STTEngine, STTUnavailableError
from sentinel_core.stt.listener import VoiceListener
from sentinel_core.stt.mic import list_input_devices
from sentinel_core.stt.textfix import clean_transcript

router = APIRouter()

# 送られてくる WAV の大きさの上限(16kHz・16bit・モノラルの 60 秒で約 1.9MB。余裕を見て)
MAX_WAV_BYTES = 8 * 1024 * 1024


def _engine(request: Request) -> STTEngine | None:
    engine: STTEngine | None = request.app.state.stt
    return engine


@router.get("/stt")
async def get_stt(request: Request) -> dict[str, Any]:
    """エンジン・モデル・入っているか・読み込み済みか。"""
    engine = _engine(request)
    listening = request.app.state.listener.status()
    prefs = request.app.state.voice_prefs.to_json()
    if engine is None:
        return {
            "engine": None,
            "model": None,
            "installed": False,
            "loaded": False,
            "settings": prefs,
            **listening,
        }
    return {
        "settings": prefs,  # 歯車の値(enabled / confirm / mic_device)
        "engine": engine.name,
        "model": engine.model,
        "installed": engine.is_installed(),
        "loaded": engine.loaded,
        **listening,  # state(idle / listening / transcribing)と mode
    }


@router.post("/stt/transcribe")
async def transcribe(request: Request) -> dict[str, Any]:
    """本文に WAV のバイト列をそのまま入れて送る。聞き取った文字と、整えた後の文字を返す。

    text が null なら「送らない聞き取り」(空・つなぎ言葉だけ・決まった幻聴)。
    """
    engine = _engine(request)
    if engine is None:
        raise HTTPException(status_code=503, detail="音声入力はオフです(config の stt.engine)")
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="WAV が空です")
    if len(body) > MAX_WAV_BYTES:
        raise HTTPException(status_code=413, detail="WAV が大きすぎます(1分くらいまで)")
    cfg = request.app.state.settings.data["stt"]
    try:
        # 小さすぎる録音は持ち上げてから聞き取る(マイクの音量が低い PC があるため)
        audio = normalize_gain(read_wav(body))
        result = await engine.transcribe(audio)
    except STTUnavailableError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    return {
        "raw_text": result.text,
        "text": clean_transcript(
            result.text, cfg.get("replace") or {}, cfg.get("drop_phrases") or []
        ),
        "audio_seconds": result.audio_seconds,
        "elapsed_ms": result.elapsed_ms,
        "load_ms": result.load_ms,
    }


# ---------- マイクで聞く(PR2) ----------


class ListenIn(BaseModel):
    # toggle = 押して話し、黙ったら自動で終わる / hold = 押している間だけ(離したら stop)
    mode: Literal["toggle", "hold"] = "toggle"
    # false = マイクテスト(聞き取った文を画面に返すだけで、チャットへは送らない)
    send: bool = True
    # 画面が今使っている会話。声の返事を同じ会話に続ける(無ければコアが決める)
    session_id: str | None = None
    # 会話モードで、エヴァが言い終えたあと画面が自分から聞き始めた回
    follow: bool = False


class ModeIn(BaseModel):
    mode: Literal["toggle", "hold"]


@router.post("/stt/listen")
async def listen_start(body: ListenIn, request: Request) -> dict[str, Any]:
    """聞き始める。結果(聞き取った文・送ったか)は WS の {"type": "stt"} で届く。"""
    listener: VoiceListener = request.app.state.listener
    try:
        return await listener.start(
            body.mode, send=body.send, session_id=body.session_id, follow=body.follow
        )
    except STTUnavailableError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e


@router.post("/stt/listen/mode")
async def listen_mode(body: ModeIn, request: Request) -> dict[str, Any]:
    """聞いている途中で聞き方を変える(キーを短く押して離したら hold → toggle)。"""
    listener: VoiceListener = request.app.state.listener
    return await listener.set_mode(body.mode)


@router.post("/stt/listen/stop")
async def listen_stop(request: Request) -> dict[str, Any]:
    """聞くのを終えて文字にする(長押しのキーを離したとき)。文字にし終わるまで待って返す。"""
    listener: VoiceListener = request.app.state.listener
    await listener.stop()
    return listener.status()


@router.post("/stt/listen/cancel")
async def listen_cancel(request: Request) -> dict[str, Any]:
    """聞いた音を捨てて終える。"""
    listener: VoiceListener = request.app.state.listener
    await listener.cancel()
    return listener.status()


@router.get("/stt/devices")
async def devices() -> dict[str, Any]:
    """入力に使えるマイクの一覧(config の stt.mic_device に番号か名前を書く)。"""
    return {"devices": list_input_devices()}


# ---------- 歯車「声で話す」(PR4) ----------


@router.get("/stt/settings")
async def get_settings(request: Request) -> dict[str, Any]:
    result: dict[str, Any] = request.app.state.voice_prefs.to_json()
    return result


@router.patch("/stt/settings")
async def patch_settings(body: dict[str, Any], request: Request) -> dict[str, Any]:
    """歯車で変えた値を保存する(enabled / confirm / conversation / mic_device)。"""
    prefs = request.app.state.voice_prefs
    try:
        prefs.update(body)
    except (ValueError, TypeError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    result: dict[str, Any] = prefs.to_json()
    return result
