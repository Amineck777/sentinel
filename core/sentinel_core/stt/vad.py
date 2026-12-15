"""話し始め・話し終わりを見る(Silero VAD、ADR 0125 §2)。

VAD = Voice Activity Detection。音の中の「人が話している部分」だけを切り出す。
- 押して話す(トグル)ときは、話し終わってから end_silence_ms だけ黙ったら自動で終える
- 計測(bench_stt.py)では、録音の前後の無音を落としてから聞き取らせる

sherpa-onnx に入っている VoiceActivityDetector を包む。モデルは silero_vad.onnx(0.6MB)。
16kHz の音を 512 サンプル(32ミリ秒)ずつ渡す決まり。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sentinel_core.stt.base import Audio, STTUnavailableError

VAD_RATE = 16000  # Silero VAD が受け取るサンプリング周波数
WINDOW = 512  # 1回に渡すサンプル数(16kHz で 32ミリ秒)


class SileroVad:
    """Silero VAD。threshold は「話している」とみなす確からしさ(0〜1)。"""

    def __init__(
        self,
        model_path: Path,
        *,
        threshold: float = 0.5,
        end_silence_ms: int = 600,
        min_speech_ms: int = 250,
        max_speech_s: float = 30.0,
    ) -> None:
        if not model_path.exists():
            raise STTUnavailableError(
                "silero_vad.onnx がありません。scripts/setup_stt.py を実行してください。"
            )
        import sherpa_onnx

        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = str(model_path)
        cfg.silero_vad.threshold = threshold
        # これだけ黙ったら「話し終わり」(短すぎると息つぎで切れる、長すぎると返事が遅れる)
        cfg.silero_vad.min_silence_duration = end_silence_ms / 1000
        # これより短い音(咳・机を叩く音)は話とみなさない
        cfg.silero_vad.min_speech_duration = min_speech_ms / 1000
        cfg.silero_vad.max_speech_duration = max_speech_s
        cfg.silero_vad.window_size = WINDOW
        cfg.sample_rate = VAD_RATE
        cfg.num_threads = 1
        self._vad: Any = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)

    def speech_only(self, audio: Audio, pad_ms: int = 300) -> Audio:
        """録音から「最初に話し始めた所〜最後に話し終えた所」を切り出す。話が無ければ空の Audio。

        - 前後に pad_ms ずつ余白を付ける。Silero VAD は声がはっきりしてから「話し始め」とするので、
          「ただいま」の「た」のような弱い出だしが切れてしまう(2026-12-15 の実機計測で、
          文の頭が欠けて正確さが大きく落ちた)
        - 途中の間(息つぎ)は消さない。区切れごとにつなぐと、言葉の間の切れ目がおかしくなるため
        16kHz でない音は受け付けない(録音は 16kHz で行う決まり。bench_stt.py も同じ)。
        """
        import numpy as np

        if audio.sample_rate != VAD_RATE:
            raise STTUnavailableError(f"VAD は {VAD_RATE}Hz の音だけ扱えます")
        pcm = np.frombuffer(audio.pcm, dtype="<i2")
        samples = pcm.astype(np.float32) / 32768.0
        self._vad.reset()
        for i in range(0, len(samples), WINDOW):
            self._vad.accept_waveform(samples[i : i + WINDOW])
        self._vad.flush()  # 最後の話の終わりを確定させる
        first: int | None = None
        last = 0
        while not self._vad.empty():
            seg = self._vad.front
            start = int(seg.start)
            first = start if first is None else min(first, start)
            last = max(last, start + len(seg.samples))
            self._vad.pop()
        if first is None:
            return Audio(pcm=b"", sample_rate=VAD_RATE)
        pad = VAD_RATE * pad_ms // 1000
        cut = pcm[max(0, first - pad) : min(len(pcm), last + pad)]
        return Audio(pcm=cut.tobytes(), sample_rate=VAD_RATE)
