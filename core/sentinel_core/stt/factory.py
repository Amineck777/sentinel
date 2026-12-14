"""config の stt: から STT エンジンを作る。新しいエンジンはここに足す。

stt.engine の値:
  - "sherpa_onnx" … sherpa-onnx(既定。モデルは stt.model で選ぶ)
  - "none"        … 音声入力を使わない
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sentinel_core.stt.base import STTEngine
from sentinel_core.stt.models import DEFAULT_MODEL, MODELS, stt_dir
from sentinel_core.stt.sherpa_engine import SherpaOnnxEngine
from sentinel_core.stt.textfix import hotwords_from


def make_stt_engine(stt_cfg: dict[str, Any], data_dir: Path) -> STTEngine | None:
    """engine が "none" や未知の名前、知らないモデル名なら None(音声入力なしで動く)。

    モデルの読み込みはここではしない(最初に聞き取るとき。起動を遅くしないため)。
    """
    name = str(stt_cfg.get("engine") or "none")
    if name != "sherpa_onnx":
        # 例: if name == "faster_whisper": return FasterWhisperEngine(...)
        return None
    spec = MODELS.get(str(stt_cfg.get("model") or DEFAULT_MODEL))
    if spec is None:
        return None
    return SherpaOnnxEngine(
        base_dir=stt_dir(data_dir, stt_cfg.get("dir")),
        spec=spec,
        threads=int(stt_cfg.get("threads") or 4),
        device=str(stt_cfg.get("device") or "cpu"),
        language=str(stt_cfg.get("language") or "ja"),
        hotwords=hotwords_from(stt_cfg.get("replace") or {}, stt_cfg.get("hotwords") or []),
    )
