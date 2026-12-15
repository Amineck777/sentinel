"""聞きながら「話し終わったか」を見る(トグルで聞くときの自動の終わり。ADR 0125 §5 案B)。

SpeechDetector は 32ミリ秒ずつ音を受け取り、「今話しているか」を返す差し込み口。
本物は Silero VAD(sherpa-onnx の VoiceActivityDetector)。VAD は話し声が途切れても
min_silence_duration(= end_silence_ms)のあいだは「話している」と言い続けるので、
「一度話し始めたあと、話していない」になった時点が話し終わり。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from sentinel_core.stt.base import STTUnavailableError
from sentinel_core.stt.vad import VAD_RATE, WINDOW


class SpeechDetector(Protocol):
    def reset(self) -> None: ...

    def feed(self, pcm: bytes) -> bool:
        """16bit PCM を足し、今話しているかを返す。"""
        ...


class SileroDetector:
    """Silero VAD で話しているかを見る。音は小さくても拾えるよう持ち上げてから渡す。"""

    def __init__(
        self,
        model_path: Path,
        *,
        threshold: float = 0.5,
        end_silence_ms: int = 600,
        max_gain: float = 30.0,
    ) -> None:
        if not model_path.exists():
            raise STTUnavailableError(
                "silero_vad.onnx がありません。scripts/setup_stt.py を実行してください。"
            )
        import numpy as np
        import sherpa_onnx

        self._np = np
        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = str(model_path)
        cfg.silero_vad.threshold = threshold
        cfg.silero_vad.min_silence_duration = end_silence_ms / 1000
        cfg.silero_vad.min_speech_duration = 0.25
        cfg.silero_vad.window_size = WINDOW
        cfg.sample_rate = VAD_RATE
        cfg.num_threads = 1
        self._vad: Any = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)
        # マイクの音が小さい PC でも話し声と分かるよう、ここまでで一番大きかった音が
        # 最大の5割になる倍率で大きくして渡す(max_gain まで。無音の雑音をうるさくしない)。
        # 録音そのものは変えない(聞き取りの前の持ち上げは audio.normalize_gain で別に行う)
        self._max_gain = max_gain
        self._peak = 0.0
        self._buf = np.zeros(0, dtype=np.float32)

    def reset(self) -> None:
        self._vad.reset()
        self._peak = 0.0
        self._buf = self._np.zeros(0, dtype=self._np.float32)

    def feed(self, pcm: bytes) -> bool:
        np = self._np
        x = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        if len(x):
            self._peak = max(self._peak, float(np.abs(x).max()))
        gain = min(self._max_gain, 0.5 / max(self._peak, 1e-4))
        self._buf = np.concatenate([self._buf, np.clip(x * max(gain, 1.0), -1.0, 1.0)])
        # VAD は 512 サンプルずつ渡す決まり。余りは次に回す
        while len(self._buf) >= WINDOW:
            self._vad.accept_waveform(self._buf[:WINDOW])
            self._buf = self._buf[WINDOW:]
        # 区切りの終わった話はためておく必要が無いので捨てる(メモリを増やさない)
        while not self._vad.empty():
            self._vad.pop()
        return bool(self._vad.is_speech_detected())
