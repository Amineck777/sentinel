"""STT(音声認識)の差し込み口(ADR 0125、ポート&アダプタ)。

TTS(`tts/base.py`)と同じ考え方で、エンジンはこの `STTEngine` の形さえ満たせば
差し替えられる。今は sherpa-onnx(`sherpa_engine.py`)だけ。faster-whisper などを
足すときは同じ形のクラスを書き、`factory.make_stt_engine` に1行足す。

音声は「16bit・モノラルの PCM のバイト列 + サンプリング周波数」で受け渡す。
numpy などに依存しない形にしておくと、テストや API で扱いやすいため。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class STTUnavailableError(Exception):
    """エンジンやモデルが使えない・聞き取りに失敗した。文面はそのまま画面に出す。"""


@dataclass(frozen=True)
class Audio:
    """聞き取る音声。pcm は 16bit 符号付き・リトルエンディアン・モノラル。"""

    pcm: bytes
    sample_rate: int

    @property
    def seconds(self) -> float:
        # 1サンプル = 2バイト
        return len(self.pcm) / 2 / self.sample_rate if self.sample_rate else 0.0


@dataclass(frozen=True)
class Transcript:
    """聞き取りの結果。text はエンジンが返したそのままの文字(整える前)。"""

    text: str
    audio_seconds: float
    elapsed_ms: int  # 文字にするのにかかった時間(モデルの読み込みは含まない)
    load_ms: int = 0  # この呼び出しでモデルを読み込んだならその時間。読み込み済みなら 0


class STTEngine(Protocol):
    """STT エンジンの差し込み口。"""

    name: str
    model: str

    def is_installed(self) -> bool:
        """モデルのファイルが揃っているか(読み込みはしない。軽い確認だけ)。"""
        ...

    @property
    def loaded(self) -> bool: ...

    async def transcribe(self, audio: Audio) -> Transcript: ...

    async def unload(self) -> None:
        """モデルをメモリから外す(しばらく使わないとき RAM を返すため)。"""
        ...
