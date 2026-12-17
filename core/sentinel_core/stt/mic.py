"""マイクから音を取る(ADR 0125 §2。録音はコアで行う)。

MicSource は「開く・閉じる」だけの差し込み口。テストでは決まった音を流す偽物を使う。
本物は sounddevice(PortAudio)で 16kHz・モノラル・16bit を 32ミリ秒(512 サンプル)ずつ受け取る。

マイクは聞いている間だけ開く(プライバシーのため。ADR 0125「マイクは聞いている間だけ開く」)。
sounddevice のコールバックは別スレッドで呼ばれるので、受け取った音は
`loop.call_soon_threadsafe` でイベントループ側のキューへ渡す。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any, Protocol

from sentinel_core.stt.base import STTUnavailableError

log = logging.getLogger("sentinel.stt")

RATE = 16000  # 録音のサンプリング周波数(VAD とモデルに合わせる)
BLOCK = 512  # 1回に受け取るサンプル数(16kHz で 32ミリ秒。Silero VAD の窓と同じ)


class MicSource(Protocol):
    """マイクの差し込み口。on_chunk には 16bit・モノラル PCM のバイト列が届く。"""

    def open(self, on_chunk: Callable[[bytes], None]) -> None: ...

    def close(self) -> None: ...


class SoundDeviceMic:
    """sounddevice でマイクを開く。device は番号か名前(None なら Windows の既定のマイク)。"""

    def __init__(self, device: int | str | None = None) -> None:
        self.device = device
        self._stream: Any = None

    def open(self, on_chunk: Callable[[bytes], None]) -> None:
        try:
            import sounddevice as sd
        except ImportError as e:
            raise STTUnavailableError(
                'sounddevice が入っていません。pip install -e "core[stt]" を実行してください。'
            ) from e
        except OSError as e:  # PortAudio(音の部品)が見つからない
            raise STTUnavailableError(f"マイクを使う部品を読み込めません: {e}") from e
        loop = asyncio.get_running_loop()

        def callback(indata: Any, frames: int, time: Any, status: Any) -> None:
            # 別スレッド。ここで重いことはせず、バイト列にしてイベントループへ渡すだけ
            loop.call_soon_threadsafe(on_chunk, bytes(indata))

        try:
            self._stream = sd.RawInputStream(
                samplerate=RATE,
                channels=1,
                dtype="int16",
                blocksize=BLOCK,
                device=self.device,
                callback=callback,
            )
            self._stream.start()
        except Exception as e:  # マイクが無い・他のアプリが占有している など
            self._stream = None
            log.exception("マイクを開けませんでした")
            raise STTUnavailableError(f"マイクを開けませんでした: {e}") from e

    def close(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:  # 閉じるときの失敗は記録だけ(次に開ければよい)
                log.exception("マイクを閉じるときに失敗しました")
            self._stream = None


def list_input_devices() -> list[dict[str, Any]]:
    """入力に使える機器の一覧(歯車でマイクを選ぶため)。sounddevice が無ければ空。"""
    try:
        import sounddevice as sd
    except (ImportError, OSError):
        # OSError: sounddevice はあるが PortAudio(音の部品)が無い PC。一覧は空にする
        return []
    out: list[dict[str, Any]] = []
    default_in = sd.default.device[0] if sd.default.device else None
    # Windows では同じマイクが仕組み(MME・DirectSound・WASAPI)ごとに何度も並ぶ。
    # 歯車で選びやすいよう、既定の仕組み(Windows では MME)のものだけにする
    try:
        host = int(sd.default.hostapi)
    except Exception:
        host = -1
    for i, d in enumerate(sd.query_devices()):
        if host >= 0 and int(d.get("hostapi", host)) != host:
            continue
        if int(d.get("max_input_channels", 0)) > 0:
            out.append({"id": i, "name": str(d.get("name", "")), "default": i == default_in})
    return out
