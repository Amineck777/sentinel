"""マイクで聞いて、文字にして、チャットへ送る係(ADR 0125 PR2)。

流れ:
  start()  … マイクを開く。WS に {"type": "stt", "state": "listening"} を流す
  (聞いている間) 32ミリ秒ごとに音をため、0.1秒ごとに音量(level)を流す
     - トグル(mode="toggle"): 話し始めたあと黙ったら(end_silence_ms)自動で終える
     - 長押し(mode="hold"): キーを離したとき(stop())に終える
     - どちらも: 話さないまま no_speech_timeout_s 過ぎたら取りやめ、max_seconds で打ち切り
  終える   … マイクを閉じる → 小さい音を持ち上げる → 前後の無音を落とす → 文字にする
            → 整える(言い直し辞書・つなぎ言葉を捨てる)→ チャットへ送る

時間は「受け取った音の長さ」で数える(壁時計ではない)。マイクが止まれば時間も止まり、
テストでは偽のマイクに音を流すだけで、待たずに全部の場合を確かめられる。

マイクは聞いている間だけ開く。音声はメモリの中だけで扱い、どこにも保存しない(ADR 0125)。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from array import array
from collections.abc import Callable
from typing import Any, Literal

from sentinel_core.events import EventHub
from sentinel_core.stt.audio import normalize_gain
from sentinel_core.stt.base import Audio, STTEngine, STTUnavailableError
from sentinel_core.stt.detector import SpeechDetector
from sentinel_core.stt.mic import RATE, MicSource
from sentinel_core.stt.prefs import VoicePrefs
from sentinel_core.stt.textfix import clean_transcript

log = logging.getLogger("sentinel.stt")

Mode = Literal["toggle", "hold"]
State = Literal["idle", "listening", "transcribing"]

LEVEL_EVERY_S = 0.1  # 音量の知らせを流す間隔(画面の音量バー用)
# 話し声が聞こえないまま、これより短く終えたら文字にしない(キーの押し間違い)
TOO_SHORT_S = 1.0

# 聞き取った文をチャットへ送る関数。info は観測ログに入れる計測(stt_ms など)、
# session_id は画面が今使っている会話(None ならコアが決める)。送った会話の ID を返す
ChatStarter = Callable[[str, dict[str, Any], str | None], str]


class VoiceListener:
    def __init__(
        self,
        *,
        engine: STTEngine | None,
        hub: EventHub,
        start_chat: ChatStarter,
        mic_factory: Callable[[], MicSource],
        detector_factory: Callable[[], SpeechDetector | None],
        trimmer: Callable[[Audio], Audio] | None,
        cfg: dict[str, Any],
        on_start: Callable[[], None] | None = None,
        prefs: VoicePrefs | None = None,
    ) -> None:
        self._engine = engine
        # 聞き始めたときに呼ぶ(エヴァの読み上げの残りを捨てる。話をさえぎったら黙る)
        self._on_start = on_start
        # 歯車の「声で話す」(オン・オフ、送る前に確かめる)。テストでは無し = 初期値
        self._prefs = prefs
        # この回の聞き取りをチャットへ送るか(マイクテストでは送らない)と、送り先の会話
        self._send = True
        self._session_id: str | None = None
        self._follow = False
        self._hub = hub
        self._start_chat = start_chat
        self._mic_factory = mic_factory
        self._detector_factory = detector_factory
        self._trimmer = trimmer  # 前後の無音を落とす(vad.SileroVad.speech_only)。無ければそのまま
        self._cfg = cfg
        self.state: State = "idle"
        self.mode: Mode = "toggle"
        self._mic: MicSource | None = None
        self._detector: SpeechDetector | None = None
        self._pcm = bytearray()
        self._heard_speech = False  # 一度でも話し声と分かったか
        self._peak = 0.0  # この回で一番大きかった音(音量バーの目盛りに使う)
        self._next_level_at = 0.0
        self._finishing: asyncio.Task[None] | None = None
        self._unload_task: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[Any]] = set()

    # ---------- 外から呼ぶ ----------

    def status(self) -> dict[str, Any]:
        return {"state": self.state, "mode": self.mode if self.state != "idle" else None}

    async def start(
        self,
        mode: Mode = "toggle",
        send: bool = True,
        session_id: str | None = None,
        follow: bool = False,
    ) -> dict[str, Any]:
        """聞き始める。もう聞いている・文字にしている最中なら何もしない。

        send=False はマイクテスト(聞き取った文を画面に出すだけで、チャットへは送らない)。
        session_id は画面が今使っている会話。声の返事を同じ会話に続けるため。
        follow は会話モードで画面が自分から聞き始めた回。知らせに follow を付け、
        画面は話さずに終わっても「聞こえませんでした」を出さない。
        """
        if self._engine is None:
            raise STTUnavailableError("音声入力はオフです(config の stt.engine)")
        if self.state != "idle":
            return self.status()
        if send and self._prefs is not None and not self._prefs.enabled():
            raise STTUnavailableError("声で話すはオフです(歯車 → 声で話す)")
        if not self._engine.is_installed():
            raise STTUnavailableError(
                "音声認識のモデルがありません。scripts/setup_stt.py を実行してください。"
            )
        self.mode = mode
        self._send = send
        self._session_id = session_id
        self._follow = follow
        self._pcm = bytearray()
        self._heard_speech = False
        self._peak = 0.0
        self._next_level_at = 0.0
        self._detector = self._detector_factory()
        if self._detector is not None:
            self._detector.reset()
        mic = self._mic_factory()
        mic.open(self._on_chunk)  # 開けなければ STTUnavailableError(画面にそのまま出す)
        if send and self._on_start is not None:  # マイクテストではエヴァの声を止めない
            try:
                self._on_start()
            except Exception:  # 読み上げを止められなくても聞くのは続ける
                log.exception("聞き始めの知らせに失敗しました")
        self._mic = mic
        self.state = "listening"
        self._cancel_unload()
        if not self._engine.loaded:
            # 話している間にモデルを読み込んでおく(数秒かかるので、話し終わってから読むと待たせる)。
            # 空の音を渡すと読み込みだけして返る。失敗は聞き取りのときにまた出るので、ここは記録だけ
            self._spawn(self._warm_up())
        await self._publish({"state": "listening", "mode": mode, "test": not send})
        return self.status()

    async def set_mode(self, mode: Mode) -> dict[str, Any]:
        """聞いている途中で聞き方を変える。

        キーを短く押して離したとき、画面が hold → toggle に変える
        (押した時点では長押しか分からないので、まず hold で聞き始めている)。
        toggle にしたあとは、黙ったら _on_chunk が自動で終える。
        """
        if self.state == "listening":
            self.mode = mode
        return self.status()

    async def stop(self) -> None:
        """聞くのを終えて文字にする(長押しのキーを離したとき・もう一度押したとき)。"""
        if self.state == "listening":
            seconds = len(self._pcm) / 2 / RATE
            if self._detector is not None and not self._heard_speech and seconds < TOO_SHORT_S:
                # キーをすぐ離した・押し間違えた: 文字にせず黙って終える。
                # 2026-12-18 の実機で「うまく聞き取れませんでした」が続けて出て煩わしかったため
                if self._cancel_now():
                    await self._publish({"state": "idle", "reason": "too_short"})
                return
            self._begin_finish("stopped")
        if self._finishing is not None:
            await asyncio.shield(self._finishing)

    async def cancel(self, reason: str = "cancelled") -> None:
        """聞いた音を捨てて終える(Esc・取り消し)。文字にもしない。"""
        if self._cancel_now():
            await self._publish({"state": "idle", "reason": reason})

    def _cancel_now(self) -> bool:
        """その場で(待たずに)聞くのをやめる。やめたなら True。

        マイクのコールバックの中からも呼ぶので、状態はすぐ変える(後から届く音で二度呼ばれないように)。
        """
        if self.state != "listening":
            return False
        self._close_mic()
        self._pcm = bytearray()
        self.state = "idle"
        return True

    async def wait_idle(self) -> None:
        """文字にする・送るまで全部終わるのを待つ(テスト用)。"""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def aclose(self) -> None:
        """コアを閉じるとき。マイクを閉じ、モデルを外す。"""
        self._close_mic()
        self._cancel_unload()
        for t in list(self._tasks):
            t.cancel()
        if self._engine is not None:
            await self._engine.unload()

    async def _warm_up(self) -> None:
        assert self._engine is not None
        try:
            await self._engine.transcribe(Audio(pcm=b"", sample_rate=RATE))
        except STTUnavailableError:
            log.warning(
                "音声認識のモデルを先に読み込めませんでした(聞き取りのときにもう一度試します)"
            )

    # ---------- 聞いている間(マイクのコールバックからイベントループで呼ばれる) ----------

    def _on_chunk(self, pcm: bytes) -> None:
        if self.state != "listening":
            return  # 閉じたあとに遅れて届いた音は捨てる
        self._pcm.extend(pcm)
        seconds = len(self._pcm) / 2 / RATE
        chunk_peak = _peak(pcm)
        self._peak = max(self._peak, chunk_peak)
        if self._detector is not None:
            speaking = self._detector.feed(pcm)
            if speaking:
                self._heard_speech = True
            elif self._heard_speech and self.mode == "toggle":
                # 話し始めたあと、end_silence_ms のあいだ黙った = 話し終わり
                self._begin_finish("silence")
                return
        if seconds >= float(self._cfg.get("max_seconds") or 30):
            self._begin_finish("max_seconds")
            return
        no_speech = float(self._cfg.get("no_speech_timeout_s") or 0)
        waited_too_long = no_speech and not self._heard_speech and seconds >= no_speech
        if self._detector is not None and waited_too_long and self._cancel_now():
            # 話さないまま時間が過ぎた(押し間違い・言うことを忘れた)。送らずに終える
            self._spawn(self._publish({"state": "idle", "reason": "no_speech"}))
            return
        if seconds >= self._next_level_at:
            self._next_level_at = seconds + LEVEL_EVERY_S
            # 目盛りは「この回で一番大きかった音」が基準(マイクの音量が小さい PC でも振れるように)
            # 小さすぎる下限(0.01)だと、マイクの音量が低い PC で振れなかった(2026-12-15 実機)
            level = chunk_peak / max(self._peak, 0.001)
            self._spawn(self._publish({"state": "level", "level": round(min(1.0, level), 2)}))

    # ---------- 終える ----------

    def _begin_finish(self, reason: str) -> None:
        if self.state != "listening":
            return
        self._close_mic()
        self.state = "transcribing"
        self._finishing = self._spawn(self._finish(reason))

    async def _finish(self, reason: str) -> None:
        assert self._engine is not None
        audio = Audio(pcm=bytes(self._pcm), sample_rate=RATE)
        self._pcm = bytearray()
        heard_s = round(audio.seconds, 2)
        try:
            await self._publish({"state": "transcribing", "reason": reason})
            # 小さい音を持ち上げてから、前後の無音を落とす(実機のマイクの音が小さかったため)
            audio = normalize_gain(audio)
            if self._trimmer is not None:
                trimmed = await asyncio.to_thread(self._trimmer, audio)
                audio = trimmed if trimmed.seconds > 0 else audio
            result = await self._engine.transcribe(audio)
            text = clean_transcript(
                result.text,
                self._cfg.get("replace") or {},
                self._cfg.get("drop_phrases") or [],
            )
            if text is None:
                await self._publish(
                    {"state": "empty", "raw_text": result.text, "test": not self._send}
                )
            elif not self._send or (self._prefs is not None and self._prefs.confirm()):
                # マイクテスト・「送る前に確かめる」: 画面に文を渡すだけ(入力欄に入れるのは画面)
                await self._publish(
                    {
                        "state": "text",
                        "text": text,
                        "sent": False,
                        "test": not self._send,
                        "stt_ms": result.elapsed_ms,
                    }
                )
            else:
                sid = self._start_chat(
                    text,
                    {
                        "input": "voice",
                        "stt_ms": result.elapsed_ms,
                        "stt_load_ms": result.load_ms,
                        "heard_s": heard_s,
                        "end": reason,
                    },
                    self._session_id,
                )
                # 画面はこの知らせで「マスターの発言」をチャットに足し、会話の ID をそろえる
                await self._publish(
                    {
                        "state": "text",
                        "text": text,
                        "sent": True,
                        "test": False,
                        "session_id": sid,
                        "stt_ms": result.elapsed_ms,
                    }
                )
        except STTUnavailableError as e:
            await self._publish({"state": "error", "message": str(e)})
        except Exception as e:  # 想定外でも聞く係は止めない
            log.exception("音声入力に失敗しました")
            await self._publish({"state": "error", "message": f"音声入力に失敗しました: {e}"})
        finally:
            self.state = "idle"
            self._finishing = None
            await self._publish({"state": "idle"})
            self._schedule_unload()

    # ---------- 小物 ----------

    def _close_mic(self) -> None:
        if self._mic is not None:
            self._mic.close()
            self._mic = None

    def _schedule_unload(self) -> None:
        """しばらく使わなければモデルを外して RAM を返す(keep_loaded_minutes)。"""
        minutes = float(self._cfg.get("keep_loaded_minutes") or 0)
        if minutes <= 0 or self._engine is None:
            return
        self._cancel_unload()
        engine = self._engine

        async def later() -> None:
            await asyncio.sleep(minutes * 60)
            if self.state == "idle":
                await engine.unload()

        self._unload_task = asyncio.get_running_loop().create_task(later())

    def _cancel_unload(self) -> None:
        if self._unload_task is not None:
            self._unload_task.cancel()
            self._unload_task = None

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _publish(self, payload: dict[str, Any]) -> None:
        extra = {"follow": True} if self._follow else {}
        await self._hub.publish({"type": "stt", "t": round(time.time(), 3), **extra, **payload})


def _peak(pcm: bytes) -> float:
    """16bit PCM のいちばん大きい音(0〜1)。"""
    if len(pcm) < 2:
        return 0.0
    samples = array("h")
    samples.frombytes(pcm[: len(pcm) - len(pcm) % 2])
    with contextlib.suppress(ValueError):
        return max(abs(min(samples)), max(samples)) / 32768
    return 0.0
