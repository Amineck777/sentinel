"""音声入力(STT、ADR 0125)の状態と、WAV を1つ文字にする API。

PR1 では計測とマイクテストの土台として「WAV を送ると文字が返る」だけを用意する。
マイクを開いて聞く流れ(/stt/listen)は PR2 で足す。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from sentinel_core.stt.audio import normalize_gain, read_wav
from sentinel_core.stt.base import STTEngine, STTUnavailableError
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
    if engine is None:
        return {"engine": None, "model": None, "installed": False, "loaded": False}
    return {
        "engine": engine.name,
        "model": engine.model,
        "installed": engine.is_installed(),
        "loaded": engine.loaded,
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
