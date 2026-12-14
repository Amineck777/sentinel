"""sherpa-onnx で音声を文字にするエンジン(ADR 0125 §3)。

sherpa-onnx は ONNX Runtime の上で多くの音声認識モデルを動かせるライブラリ。
- Windows でも pip だけで入る(CUDA の DLL を合わせる手間が無い)
- Qwen3-ASR・SenseVoice・Whisper を同じ書き方で使える(models.py の kind で切り替え)
- 話し始め・終わりを見る Silero VAD も同じライブラリに入っている(vad.py)

既定は CPU で動かす。VRAM(8GB)は会話の LLM(e4b)に全部残すため(ADR 0125 §4)。

モデルは最初に聞き取るときに読み込み(数秒かかる)、`unload()` で外せる。
読み込みと聞き取りは重いので、別スレッドで行ってイベントループを止めない。
sherpa_onnx と numpy は任意の依存(pip install -e ".[stt]")。無ければ使えないと返すだけ。
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any

from sentinel_core.stt.base import Audio, STTUnavailableError, Transcript
from sentinel_core.stt.models import ModelSpec, is_installed, model_dir

log = logging.getLogger("sentinel.stt")

INSTALL_HINT = (
    "音声認識のモデルがありません。"
    "core\\.venv\\Scripts\\python.exe scripts\\setup_stt.py を実行してください。"
)


def sherpa_available() -> bool:
    """sherpa_onnx と numpy が import できるか。"""
    try:
        import numpy  # noqa: F401
        import sherpa_onnx  # noqa: F401
    except ImportError:
        return False
    return True


class SherpaOnnxEngine:
    """sherpa-onnx の OfflineRecognizer を包む。1つのモデルを持つ。"""

    name = "sherpa_onnx"

    def __init__(
        self,
        base_dir: Path,
        spec: ModelSpec,
        *,
        threads: int = 4,
        device: str = "cpu",
        language: str = "ja",
        hotwords: list[str] | None = None,
    ) -> None:
        self.base_dir = base_dir
        self.spec = spec
        self.model = spec.id
        self.threads = max(1, threads)
        # sherpa-onnx の provider。"cuda" は onnxruntime-gpu 版が要る(PC 買い替え後の想定)
        self.device = device
        self.language = language
        self.hotwords = hotwords or []
        self._recognizer: Any = None
        self._lock = asyncio.Lock()  # 読み込みと聞き取りを同時に走らせない

    def is_installed(self) -> bool:
        return is_installed(self.base_dir, self.spec)

    @property
    def loaded(self) -> bool:
        return self._recognizer is not None

    def _build(self) -> Any:
        """モデルの種類ごとに OfflineRecognizer を作る(別スレッドで呼ぶ。数秒かかる)。"""
        import sherpa_onnx

        d = model_dir(self.base_dir, self.spec)
        f = {k: str(d / v) for k, v in self.spec.files.items()}
        common: dict[str, Any] = {"num_threads": self.threads, "provider": self.device}
        if self.spec.kind == "qwen3_asr":
            # Qwen3-ASR は言語を自動で見分ける。出てきやすい言葉(エヴァ等)はヒントで渡せる
            return sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
                conv_frontend=f["conv_frontend"],
                encoder=f["encoder"],
                decoder=f["decoder"],
                tokenizer=f["tokenizer"],
                hotwords=",".join(self.hotwords),
                **common,
            )
        if self.spec.kind == "sense_voice":
            return sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=f["model"],
                tokens=f["tokens"],
                language=self.language,
                use_itn=True,  # 数字などを読みやすい形にする(「にじゅう」→「20」)
                **common,
            )
        if self.spec.kind == "whisper":
            return sherpa_onnx.OfflineRecognizer.from_whisper(
                encoder=f["encoder"],
                decoder=f["decoder"],
                tokens=f["tokens"],
                language=self.language,
                **common,
            )
        raise STTUnavailableError(f"知らないモデルの種類です: {self.spec.kind}")

    async def _ensure_loaded(self) -> int:
        """読み込まれていなければ読み込む。読み込んだならその時間(ミリ秒)を返す。"""
        if self._recognizer is not None:
            return 0
        if not sherpa_available():
            raise STTUnavailableError(
                "sherpa-onnx が入っていません。"
                'core\\.venv\\Scripts\\pip install -e "core[stt]" を実行してください。'
            )
        if not self.is_installed():
            raise STTUnavailableError(INSTALL_HINT)
        t0 = time.perf_counter()
        try:
            self._recognizer = await asyncio.to_thread(self._build)
        except STTUnavailableError:
            raise
        except Exception as e:  # ONNX の読み込み失敗など。中身はログへ、画面には短く
            log.exception("STT モデルの読み込みに失敗")
            raise STTUnavailableError(f"音声認識のモデルを読み込めませんでした: {e}") from e
        ms = int((time.perf_counter() - t0) * 1000)
        log.info("STT モデル %s を読み込みました(%d ms)", self.model, ms)
        return ms

    def _decode(self, audio: Audio) -> str:
        """1つの発話を文字にする(別スレッドで呼ぶ)。"""
        import numpy as np

        # 16bit 整数を -1.0〜1.0 の小数にする(sherpa-onnx が受け取る形)
        samples = np.frombuffer(audio.pcm, dtype="<i2").astype(np.float32) / 32768.0
        stream = self._recognizer.create_stream()
        if self.spec.kind == "whisper":
            # Whisper は「音声1秒あたり 6 トークンまで」で打ち切る決まりがあり、
            # 日本語(1文字=1トークン前後)だと文の後ろが切れる。余裕を持たせる
            stream.set_option("max_tokens_per_second", "25")
        # サンプリング周波数が 16kHz でなくても、sherpa-onnx が中で合わせ直す
        stream.accept_waveform(audio.sample_rate, samples)
        self._recognizer.decode_stream(stream)
        return str(stream.result.text)

    async def transcribe(self, audio: Audio) -> Transcript:
        async with self._lock:
            load_ms = await self._ensure_loaded()
            if audio.seconds <= 0:
                return Transcript(text="", audio_seconds=0.0, elapsed_ms=0, load_ms=load_ms)
            t0 = time.perf_counter()
            try:
                text = await asyncio.to_thread(self._decode, audio)
            except Exception as e:
                log.exception("STT の聞き取りに失敗")
                raise STTUnavailableError(f"聞き取りに失敗しました: {e}") from e
            return Transcript(
                text=text.strip(),
                audio_seconds=round(audio.seconds, 3),
                elapsed_ms=int((time.perf_counter() - t0) * 1000),
                load_ms=load_ms,
            )

    async def unload(self) -> None:
        async with self._lock:
            if self._recognizer is not None:
                self._recognizer = None  # 参照を外せば ONNX Runtime のメモリも返る
                log.info("STT モデル %s を外しました", self.model)
