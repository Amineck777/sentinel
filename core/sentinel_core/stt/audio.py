"""WAV ファイル(バイト列)を STT に渡せる形(16bit・モノラル PCM)にする。

標準ライブラリの wave と array だけで書く(numpy が無くても API とテストが動くように)。
"""

from __future__ import annotations

import io
import sys
import wave
from array import array

from sentinel_core.stt.base import Audio, STTUnavailableError


def read_wav(data: bytes) -> Audio:
    """WAV のバイト列を読む。16bit 以外やステレオは扱える形に直す。

    - ステレオは左右の平均でモノラルにする(マイクによってはステレオで録れるため)
    - 8bit / 24bit / 32bit は 16bit に丸める
    サンプリング周波数はそのまま(合わせ直しはエンジン側の仕事。sherpa-onnx は自前で直す)。
    """
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            channels = w.getnchannels()
            width = w.getsampwidth()
            rate = w.getframerate()
            frames = w.readframes(w.getnframes())
    except (wave.Error, EOFError) as e:
        raise STTUnavailableError(f"WAV として読めませんでした: {e}") from e
    samples = _to_int16(frames, width)
    if channels > 1:
        samples = _downmix(samples, channels)
    return Audio(pcm=samples.tobytes(), sample_rate=rate)


def _to_int16(frames: bytes, width: int) -> array[int]:
    """いろいろなビット数のサンプルを 16bit 符号付きの配列にする。"""
    if width == 2:
        out = array("h")
        out.frombytes(frames)
        if sys.byteorder == "big":  # WAV は常にリトルエンディアン
            out.byteswap()
        return out
    if width == 1:
        # 8bit WAV は 0〜255(128 が無音)の符号なし
        return array("h", ((b - 128) << 8 for b in frames))
    if width in (3, 4):
        # 上位 2 バイトだけ取る(下位は細かすぎて聞き取りには要らない)
        step = width
        return array(
            "h",
            (
                int.from_bytes(frames[i + step - 2 : i + step], "little", signed=True)
                for i in range(0, len(frames) - step + 1, step)
            ),
        )
    raise STTUnavailableError(f"{width * 8}bit の WAV には対応していません")


def _downmix(samples: array[int], channels: int) -> array[int]:
    """チャンネルの平均を取ってモノラルにする。"""
    n = len(samples) // channels
    return array(
        "h", (sum(samples[i * channels : (i + 1) * channels]) // channels for i in range(n))
    )


def to_wav(audio: Audio) -> bytes:
    """Audio を WAV のバイト列に戻す(計測用の録音を保存するときに使う)。"""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(audio.sample_rate)
        w.writeframes(audio.pcm)
    return buf.getvalue()
