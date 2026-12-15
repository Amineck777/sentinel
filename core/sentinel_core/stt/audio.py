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


def peak_ratio(audio: Audio) -> float:
    """音の大きさの目安(0〜1)。いちばん大きい音が、録れる最大の何割か。

    ぷつっという一瞬の雑音に引っぱられないよう、大きい方から 0.1% の所を使う。
    """
    samples = array("h")
    samples.frombytes(audio.pcm)
    if sys.byteorder == "big":
        samples.byteswap()
    if not samples:
        return 0.0
    levels = sorted(abs(x) for x in samples)
    return levels[int(len(levels) * 0.999) - 1 if len(levels) > 1 else 0] / 32768


def normalize_gain(audio: Audio, target: float = 0.5, max_gain: float = 30.0) -> Audio:
    """小さすぎる録音を、聞き取りやすい大きさまで持ち上げる(自動音量調整)。

    2026-12-15 の実機計測で、マイクの音が最大の 1% ほどしかなく(-40dB くらい)、
    VAD とモデルが弱い出だし(「ただいま」の「た」など)を拾えなかった。
    - いちばん大きい所が target(最大の5割)になるよう、全体を同じ倍率で大きくする
    - 倍率は max_gain まで(無音や雑音だけの録音を、うるさい雑音にしないため)
    - もともと十分大きい音は小さくしない
    """
    peak = peak_ratio(audio)
    if peak <= 0:
        return audio
    gain = min(max_gain, target / peak)
    if gain <= 1.0:
        return audio
    samples = array("h")
    samples.frombytes(audio.pcm)
    if sys.byteorder == "big":
        samples.byteswap()
    out = array("h", (max(-32768, min(32767, int(x * gain))) for x in samples))
    if sys.byteorder == "big":
        out.byteswap()
    return Audio(pcm=out.tobytes(), sample_rate=audio.sample_rate)
