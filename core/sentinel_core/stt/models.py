"""使える STT モデルの一覧(名前・種類・入手先・中のファイル名)。

scripts/setup_stt.py がここを見てダウンロードし、sherpa_engine.py がここを見て読み込む。
モデルは {APP_DATA}/sentinel/stt/models/<dir>/ に置く(git には入れない。ADR 0125)。

モデルを足すときは MODELS に1つ足す。sherpa-onnx が対応している種類(kind)なら
エンジンのコードは変えなくてよい。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# sherpa-onnx 公式の配布場所(GitHub Releases)
SHERPA_RELEASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models"

# 話し始め・話し終わりを見る Silero VAD(1ファイル、0.6MB)
VAD_FILE = "silero_vad.onnx"
VAD_URL = f"{SHERPA_RELEASE}/{VAD_FILE}"

STT_DIR_NAME = "stt"  # {APP_DATA}/sentinel/ の下の置き場所


@dataclass(frozen=True)
class ModelSpec:
    """1つのモデル。files は kind ごとの役割 → dir の中のファイル名。"""

    id: str  # config の stt.model に書く名前
    kind: str  # "qwen3_asr" / "sense_voice" / "whisper"
    dir: str  # 展開したフォルダ名
    url: str | None  # ダウンロード先(.tar.bz2)。None なら手で置く
    files: dict[str, str]
    size_mb: int  # ダウンロードの大きさの目安
    note: str = ""


MODELS: dict[str, ModelSpec] = {
    m.id: m
    for m in (
        ModelSpec(
            id="qwen3-asr-0.6b",
            kind="qwen3_asr",
            dir="sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25",
            url=f"{SHERPA_RELEASE}/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25.tar.bz2",
            files={
                "conv_frontend": "conv_frontend.onnx",
                "encoder": "encoder.int8.onnx",
                "decoder": "decoder.int8.onnx",
                "tokenizer": "tokenizer",
            },
            size_mb=840,
            note="既定。日本語の正確さと速さのつり合いが良い(RAM 約2GB)",
        ),
        ModelSpec(
            # 1.7B は sherpa-onnx 公式の GitHub 配布が無い(ModelScope / Hugging Face のみ)。
            # 自分でダウンロードして、この dir 名で models/ に置く(MAINTENANCE.md「声で話す」)
            id="qwen3-asr-1.7b",
            kind="qwen3_asr",
            dir="sherpa-onnx-qwen3-asr-1.7B-int8",
            url=None,
            files={
                "conv_frontend": "conv_frontend.onnx",
                "encoder": "encoder.int8.onnx",
                "decoder": "decoder.int8.onnx",
                "tokenizer": "tokenizer",
            },
            size_mb=2400,
            note="いちばん正確だが CPU では遅め(RAM 約3.5GB)。手で置く",
        ),
        ModelSpec(
            id="sense-voice",
            kind="sense_voice",
            # 2025-09-09 版は日本語を指定しても広東語と見分けてしまう(2026-12-14 に確認)ので、
            # 日本語を正しく扱える 2024-07-17 版を使う
            dir="sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17",
            url=f"{SHERPA_RELEASE}/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2",
            files={"model": "model.int8.onnx", "tokens": "tokens.txt"},
            size_mb=160,
            note="とても速いが日本語の正確さは下がる(予備)",
        ),
        ModelSpec(
            id="whisper-turbo",
            kind="whisper",
            dir="sherpa-onnx-whisper-turbo",
            url=f"{SHERPA_RELEASE}/sherpa-onnx-whisper-turbo.tar.bz2",
            files={
                "encoder": "turbo-encoder.int8.onnx",
                "decoder": "turbo-decoder.int8.onnx",
                "tokens": "turbo-tokens.txt",
            },
            size_mb=540,
            note="雑音に強い。CPU では Qwen3-ASR より遅め",
        ),
    )
}

DEFAULT_MODEL = "qwen3-asr-0.6b"


def stt_dir(data_dir: Path, configured: str | None = None) -> Path:
    """STT のファイル置き場。config の stt.dir があればそこ。"""
    return Path(configured).expanduser() if configured else data_dir / STT_DIR_NAME


def model_dir(base: Path, spec: ModelSpec) -> Path:
    return base / "models" / spec.dir


def vad_path(base: Path) -> Path:
    return base / VAD_FILE


def is_installed(base: Path, spec: ModelSpec) -> bool:
    """モデルのファイルが全部あるか。"""
    d = model_dir(base, spec)
    return all((d / f).exists() for f in spec.files.values())
