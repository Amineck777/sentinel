"""返答の読み上げ(仕様 §18.4)。

ChatService が LLM の返答を文に切り(expression.TurnExpression)、文が閉じるたびに
`Utterance.say()` で合成待ちの列に積む。1本の作業タスクが
順番に合成して `audio_chunk` イベントで画面へ送る。
画面は受け取った順に再生し、同時にアバター窓へ口パクのタイムラインを渡す。

- 新しいターンが始まったら、前のターンの未合成の文は捨てる(話の途中で次の返事が来たとき、
  古い返事を最後まで読み続けないように)。画面側も古いターンの音声は捨てる
- エンジンに繋がらないときは、そのターンで1回だけ通知し、チャット自体は止めない
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from sentinel_core.character.registry import CharacterRegistry
from sentinel_core.db import Store
from sentinel_core.events import EventHub
from sentinel_core.tts.base import Speech, TTSEngine, TTSUnavailableError, VoiceParams
from sentinel_core.turn_timing import TurnTimer

log = logging.getLogger("sentinel.tts")

ENABLED_KEY = "voice.enabled"
SPEAKER_KEY = "voice.speaker."  # + キャラID(汎用モードは "none")


def _speaker_key(char_id: str | None) -> str:
    return SPEAKER_KEY + (char_id or "none")


def speech_payload(speech: Speech) -> dict[str, Any]:
    """WS / HTTP で返す形。WAV は base64 にして JSON に載せる(仕様 §7 audio_chunk)。"""
    return {
        "format": "wav",
        "data_b64": base64.b64encode(speech.wav).decode("ascii"),
        "duration": round(speech.duration, 3),
        "visemes": [v.to_json() for v in speech.visemes] if speech.visemes is not None else None,
    }


@dataclass
class _Job:
    turn: int
    session_id: str
    seq: int
    text: str  # None ではない文。ターンの終わりは done=True で表す
    voice: VoiceParams
    done: bool = False
    emotion: str = "neutral"  # この文の表情(アバター用。expression.py)
    # この文の仕草(アバター用。gesture.py)と、その出どころ("tag" / "guess")。無ければ None
    gesture: str | None = None
    gesture_source: str | None = None
    # この文を積んだターンの読み上げ。合成の時間を、そのターンの計測(TurnTimer)に入れるため
    utter: Utterance | None = None


# Pack の voice.emotion_styles に書ける名前(ADR 0118 §5)。値は同じ話者のスタイル ID
#   normal: ふだんの声(この ID を選んでいるときだけ、スタイルを切り替える)
#   sorrow: 悲しみ・寂しさの文 / whisper: まどろみ・深夜 / angry: 怒りの文(書かなければ使わない)
STYLE_KEYS = ("normal", "sorrow", "whisper", "angry")


def pick_speaker(
    base: int | None, styles: dict[str, int], emotion: str, whisper: bool
) -> int | None:
    """文ごとの声のスタイル。悲しみ > 怒り > ささやき > ふだん の順に選ぶ。

    画面で別の声(別の話者)を選んでいるときは切り替えない(スタイル ID はその話者のものではないため)。
    """
    if base is None or styles.get("normal") != base:
        return base
    if emotion == "sorrow" and "sorrow" in styles:
        return styles["sorrow"]
    if emotion == "angry" and "angry" in styles:
        return styles["angry"]
    if whisper and "whisper" in styles:
        return styles["whisper"]
    return base


class Utterance:
    """1ターン分の読み上げ。閉じた文を受け取って合成待ちに積む。

    styles・whisper は疑似感情の気分から(声のスタイルの切り替え。無ければいつもの声のまま)。
    """

    def __init__(
        self,
        service: SpeechService,
        turn: int,
        session_id: str,
        voice: VoiceParams,
        styles: dict[str, int] | None = None,
        whisper: bool = False,
        timer: TurnTimer | None = None,
    ):
        self._service = service
        # そのターンの計測(返事の遅さの原因を見るため)。合成の時間と最初の声の時刻をここへ入れる
        self.timer = timer
        # 読み上げが終わったか(audio_done を送ったか)と、終わったときに呼ぶ関数(計測の保存)
        self._done = False
        self._on_done: Callable[[], None] | None = None
        self._turn = turn
        self._session_id = session_id
        self._voice = voice
        self._styles = styles or {}
        self._whisper = whisper
        self._seq = 0

    def say(
        self,
        text: str,
        emotion: str = "neutral",
        gesture: str | None = None,
        gesture_source: str | None = None,
    ) -> None:
        speaker = pick_speaker(self._voice.speaker, self._styles, emotion, self._whisper)
        voice = (
            self._voice if speaker == self._voice.speaker else replace(self._voice, speaker=speaker)
        )
        job = _Job(
            self._turn,
            self._session_id,
            self._seq,
            text,
            voice,
            emotion=emotion,
            gesture=gesture,
            gesture_source=gesture_source,
            utter=self,
        )
        self._service.enqueue(job)
        self._seq += 1

    def finish(self) -> None:
        self._service.enqueue(
            _Job(self._turn, self._session_id, self._seq, "", self._voice, done=True, utter=self)
        )

    def when_done(self, fn: Callable[[], None]) -> None:
        """読み上げが終わったら fn を呼ぶ(もう終わっていれば、すぐ呼ぶ)。

        声は返事の文字より遅れて終わることが多く、観測ログを書いた時点ではまだ合成中のことがある。
        そこで ChatService は、終わったときに声の時間を観測ログへ書き足す関数をここに渡す。
        """
        if self._done:
            fn()
        else:
            self._on_done = fn

    def mark_finished(self) -> None:
        """作業タスクが、このターンの終わり(audio_done)を送ったときに呼ぶ。"""
        self._done = True
        if self._on_done is not None:
            fn, self._on_done = self._on_done, None
            # 計測の書き足しに失敗しても、読み上げの作業タスクは止めない
            try:
                fn()
            except Exception:
                log.exception("声の時間を記録できませんでした")


class SpeechService:
    def __init__(
        self,
        engine: TTSEngine | None,
        store: Store,
        characters: CharacterRegistry,
        hub: EventHub,
        defaults: dict[str, Any],
    ) -> None:
        """defaults は config の voice 節(enabled / speaker_id / speed / pitch)。"""
        self._engine = engine
        self._store = store
        self._characters = characters
        self._hub = hub
        self._defaults = defaults
        self._queue: asyncio.Queue[_Job] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None
        self._turn = 0
        self._failed_turn = -1

    # --- 設定(画面の「声」から変える。kv に保存して再起動後も保つ)---

    @property
    def engine_name(self) -> str | None:
        return self._engine.name if self._engine else None

    @property
    def enabled(self) -> bool:
        saved = self._store.get_state(ENABLED_KEY)
        if saved is None:
            return bool(self._defaults.get("enabled", False))
        return saved == "1"

    def set_enabled(self, on: bool) -> None:
        self._store.set_state(ENABLED_KEY, "1" if on else "0")

    def chosen_speaker(self) -> int | None:
        """今のキャラの声: 画面で選んだもの > Pack の voice.speaker_id > config の speaker_id。"""
        saved = self._store.get_state(_speaker_key(self._characters.active_id))
        if saved:
            return int(saved)
        pack = self._characters.active_pack()
        for src in (pack.voice if pack else {}, self._defaults):
            if src.get("speaker_id") is not None:
                return int(src["speaker_id"])
        return None

    def set_speaker(self, speaker: int | None) -> None:
        key = _speaker_key(self._characters.active_id)
        self._store.set_state(key, "" if speaker is None else str(speaker))

    def voice(self, speaker: int | None = None) -> VoiceParams:
        pack = self._characters.active_pack()
        src: dict[str, Any] = {**self._defaults, **(pack.voice if pack else {})}
        return VoiceParams(
            speaker=speaker if speaker is not None else self.chosen_speaker(),
            speed=float(src.get("speed", 1.0)),
            pitch=float(src.get("pitch", 0.0)),
            intonation=float(src.get("intonation", 1.0)),
            volume=float(src.get("volume", 1.0)),
        )

    async def status(self) -> dict[str, Any]:
        available = await self._engine.is_available() if self._engine else False
        return {
            "enabled": self.enabled,
            "engine": self.engine_name,
            "available": available,
            "speaker_id": self.chosen_speaker(),
            "character_id": self._characters.active_id,
        }

    async def speakers(self) -> list[dict[str, Any]]:
        if not self._engine:
            raise TTSUnavailableError("TTS エンジンが設定されていません(config の voice.engine)。")
        return [
            {
                "name": s.name,
                "credit": s.credit,
                "styles": [{"id": st.id, "name": st.name} for st in s.styles],
            }
            for s in await self._engine.speakers()
        ]

    async def preview(self, text: str, speaker: int | None = None) -> Speech:
        if not self._engine:
            raise TTSUnavailableError("TTS エンジンが設定されていません(config の voice.engine)。")
        return await self._engine.synthesize(text, self.voice(speaker))

    # --- 返答の読み上げ ---

    def emotion_styles(self) -> dict[str, int]:
        """今のキャラの Pack の voice.emotion_styles(書き間違いの値は無視する)。"""
        pack = self._characters.active_pack()
        raw = (pack.voice if pack else {}).get("emotion_styles") or {}
        if not isinstance(raw, dict):
            return {}
        out: dict[str, int] = {}
        for k, v in raw.items():
            if k in STYLE_KEYS and isinstance(v, int) and not isinstance(v, bool):
                out[k] = v
        return out

    def begin(
        self,
        session_id: str,
        mood: dict[str, Any] | None = None,
        timer: TurnTimer | None = None,
    ) -> Utterance | None:
        """新しいターンの読み上げを始める。声がオフなら None(何もしない)。

        mood は疑似感情の気分(emotion/engine/views.py の mood)。話す速さ(±5%)とささやきに使う。
        timer はそのターンの計測。合成の時間と、最初の声が出せた時刻を入れる。
        """
        if not (self._engine and self.enabled):
            return None
        self._turn += 1
        if self._worker is None or self._worker.done():
            self._worker = asyncio.get_running_loop().create_task(self._run())
        voice = self.voice()
        if mood:
            voice = replace(voice, speed=voice.speed * float(mood.get("speed", 1.0)))
        return Utterance(
            self,
            self._turn,
            session_id,
            voice,
            styles=self.emotion_styles(),
            whisper=bool(mood and mood.get("whisper")),
            timer=timer,
        )

    def interrupt(self) -> None:
        """今のターンの残りの読み上げを捨てる(マスターが声で話し始めたとき。ADR 0125 PR3)。

        ターンの番号を1つ進めるだけ。作業係は古い番号の文を読まずに飛ばす
        (新しいターンが来たときと同じ仕組み)。画面側の再生は画面が止める。
        """
        self._turn += 1

    def enqueue(self, job: _Job) -> None:
        self._queue.put_nowait(job)

    async def _run(self) -> None:
        while True:
            job = await self._queue.get()
            if job.turn < self._turn:
                continue  # もっと新しいターンが始まった。古い文は読まない
            timer = job.utter.timer if job.utter else None
            if job.done:
                await self._hub.publish(
                    {"type": "audio_done", "session_id": job.session_id, "turn": job.turn}
                )
                if timer:
                    timer.mark("audio_done")
                if job.utter:
                    job.utter.mark_finished()
                continue
            if job.turn == self._failed_turn:
                continue  # このターンはもう失敗を通知した
            try:
                assert self._engine is not None  # begin() がエンジン無しでは Utterance を作らない
                started = time.monotonic()
                speech = await self._engine.synthesize(job.text, job.voice)
                if timer:
                    # 合成にかかった時間。1文目は「声が出るまでの待ち」に直結するので別にも残す
                    ms = round((time.monotonic() - started) * 1000)
                    timer.add_span("tts_total", ms)
                    if job.seq == 0:
                        timer.add_span("tts_first", ms)
            except TTSUnavailableError as e:
                self._failed_turn = job.turn
                await self._hub.publish({"type": "notice", "level": "warn", "text": str(e)})
                continue
            except Exception as e:  # 想定外でも作業タスクは生かしておく
                self._failed_turn = job.turn
                await self._hub.publish(
                    {"type": "notice", "level": "error", "text": f"音声合成エラー: {e}"}
                )
                continue
            await self._hub.publish(
                {
                    "type": "audio_chunk",
                    "session_id": job.session_id,
                    "turn": job.turn,
                    "seq": job.seq,
                    "text": job.text,
                    "emotion": job.emotion,
                    # 仕草は声の文に付けて送り、その文を話し始めたときに動かす(ADR 0121)
                    "gesture": job.gesture,
                    "gesture_source": job.gesture_source,
                    **speech_payload(speech),
                }
            )
            if timer:
                timer.mark("first_audio")  # 最初の声を画面へ送れた時刻(2文目からは変わらない)

    async def warm_up(self) -> str:
        """起動画面の間に、今の声のモデルを読み込んでおく(sentinel_core/startup.py)。

        読み上げがオフ・エンジンなしなら何もしない("off")。CORE はエンジンの warm_up で
        今の声の .vvm まで読む。HTTP の VOICEVOX は「使えるか」を聞くだけ
        (読み込みはアプリ側の仕事)。
        戻り値: "ok" / "off" / "failed"
        """
        if not (self._engine and self.enabled):
            return "off"
        warm = getattr(self._engine, "warm_up", None)
        if warm is not None:
            return "ok" if await warm(self.chosen_speaker()) else "failed"
        return "ok" if await self._engine.is_available() else "failed"

    async def aclose(self) -> None:
        if self._worker:
            self._worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._worker
        if self._engine:
            await self._engine.aclose()
