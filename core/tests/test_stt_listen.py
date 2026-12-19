"""音声入力 PR2: マイクで聞いて、文字にして、チャットへ送る流れ(stt/listener.py)。

本物のマイク・VAD・モデルは使わない。偽のマイクに決まった音を流し、
偽の見分け役(音が大きければ「話している」)と偽のエンジンで、全部の場合を確かめる。
時間は受け取った音の長さで数えるので、テストは待たずに終わる。
"""

from __future__ import annotations

import asyncio
from array import array
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from sentinel_core.api.app import create_app
from sentinel_core.events import EventHub
from sentinel_core.settings import DEFAULTS, Settings
from sentinel_core.stt.base import Audio, STTUnavailableError, Transcript
from sentinel_core.stt.listener import VoiceListener
from sentinel_core.stt.mic import BLOCK
from sentinel_core.stt.prefs import VoicePrefs

CHUNK_S = BLOCK / 16000  # 1回分の音の長さ(32ミリ秒)


def chunk(loud: bool) -> bytes:
    """32ミリ秒分の音。loud なら話し声のつもり(大きい音)、そうでなければ無音。"""
    amp = 3000 if loud else 0
    return array("h", [amp if i % 2 else -amp for i in range(BLOCK)]).tobytes()


class FakeMic:
    def __init__(self) -> None:
        self.on_chunk: Callable[[bytes], None] | None = None
        self.opened = 0
        self.closed = 0

    def open(self, on_chunk: Callable[[bytes], None]) -> None:
        self.on_chunk = on_chunk
        self.opened += 1

    def close(self) -> None:
        self.closed += 1

    def feed(self, seconds: float, loud: bool) -> None:
        assert self.on_chunk is not None
        for _ in range(round(seconds / CHUNK_S)):
            self.on_chunk(chunk(loud))


class FakeDetector:
    """大きい音なら話している。黙ってから silence_chunks 回たったら「話していない」に戻る
    (本物の VAD が end_silence_ms のあいだ話していると言い続けるのと同じふるまい)。"""

    def __init__(self, silence_chunks: int = 19) -> None:
        self.silence_chunks = silence_chunks  # 19 × 32ms ≒ 0.6秒
        self.quiet = 0
        self.speaking = False

    def reset(self) -> None:
        self.quiet = 0
        self.speaking = False

    def feed(self, pcm: bytes) -> bool:
        loud = max(array("h", pcm)) > 1000
        if loud:
            self.speaking = True
            self.quiet = 0
        elif self.speaking:
            self.quiet += 1
            if self.quiet >= self.silence_chunks:
                self.speaking = False
        return self.speaking


class FakeSTT:
    name = "fake"
    model = "fake-model"

    def __init__(self, text: str = "明日の天気を調べて", installed: bool = True) -> None:
        self.text = text
        self.installed = installed
        self.heard: list[Audio] = []
        self.unloaded = 0
        self.warmups = 0
        self._loaded = False

    def is_installed(self) -> bool:
        return self.installed

    @property
    def loaded(self) -> bool:
        return self._loaded

    async def transcribe(self, audio: Audio) -> Transcript:
        self._loaded = True
        if audio.seconds == 0:  # 聞き始めの先読み(読み込みだけ)
            self.warmups += 1
            return Transcript(text="", audio_seconds=0.0, elapsed_ms=0, load_ms=900)
        self.heard.append(audio)
        return Transcript(text=self.text, audio_seconds=audio.seconds, elapsed_ms=420, load_ms=0)

    async def unload(self) -> None:
        self._loaded = False
        self.unloaded += 1


def make(
    text: str = "明日の天気を調べて",
    detector: bool = True,
    **cfg_over: Any,
) -> tuple[VoiceListener, FakeMic, FakeSTT, list[tuple[str, dict[str, Any]]], list[dict[str, Any]]]:
    hub = EventHub()
    events: list[dict[str, Any]] = []
    q = hub.subscribe()
    mic = FakeMic()
    engine = FakeSTT(text)
    sent: list[tuple[str, dict[str, Any]]] = []
    cfg = {**DEFAULTS["stt"], **cfg_over}
    listener = VoiceListener(
        engine=engine,
        hub=hub,
        start_chat=lambda t, info, sid: sent.append((t, info)) or (sid or "s-voice"),
        mic_factory=lambda: mic,
        detector_factory=(lambda: FakeDetector()) if detector else (lambda: None),
        trimmer=None,
        cfg=cfg,
    )

    def drain() -> None:
        while not q.empty():
            ev = q.get_nowait()
            if ev is not None:
                events.append(ev)

    listener._drain = drain  # type: ignore[attr-defined]
    return listener, mic, engine, sent, events


async def settle(listener: VoiceListener) -> None:
    await listener.wait_idle()
    listener._drain()  # type: ignore[attr-defined]


def states(events: list[dict[str, Any]]) -> list[str]:
    return [e["state"] for e in events if e["state"] != "level"]


def test_toggle_ends_by_itself_after_silence() -> None:
    async def run() -> None:
        listener, mic, engine, sent, events = make()
        await listener.start("toggle")
        assert listener.state == "listening" and mic.opened == 1
        await asyncio.sleep(0)
        assert engine.warmups == 1  # 話している間にモデルを読み込んでおく
        mic.feed(0.3, loud=False)
        mic.feed(1.5, loud=True)  # 話す
        mic.feed(1.0, loud=False)  # 黙る → 0.6秒で自動で終わる
        await settle(listener)
        assert mic.closed == 1
        assert listener.state == "idle"
        assert sent == [
            (
                "明日の天気を調べて",
                {
                    "input": "voice",
                    "stt_ms": 420,
                    "stt_load_ms": 0,
                    "heard_s": pytest.approx(2.4, abs=0.1),
                    "end": "silence",
                },
            )
        ]
        assert states(events) == ["listening", "transcribing", "text", "idle"]
        assert any(e["state"] == "level" for e in events)
        # 終わったあとに遅れて届いた音は捨てる
        mic.feed(0.5, loud=True)
        assert len(engine.heard) == 1

    asyncio.run(run())


def test_hold_waits_for_release() -> None:
    async def run() -> None:
        listener, mic, _, sent, _ = make()
        await listener.start("hold")
        mic.feed(1.0, loud=True)
        mic.feed(2.0, loud=False)  # 長押しは黙っても終わらない
        assert listener.state == "listening"
        await listener.stop()  # キーを離した
        await settle(listener)
        assert sent and sent[0][1]["end"] == "stopped"

    asyncio.run(run())


def test_no_speech_times_out_without_sending() -> None:
    async def run() -> None:
        listener, mic, engine, sent, events = make(no_speech_timeout_s=2)
        await listener.start("toggle")
        mic.feed(2.5, loud=False)
        await settle(listener)
        assert listener.state == "idle" and mic.closed == 1
        assert sent == [] and engine.heard == []
        assert events[-1] == {**events[-1], "state": "idle", "reason": "no_speech"}

    asyncio.run(run())


def test_max_seconds_cuts_off() -> None:
    async def run() -> None:
        listener, mic, _, sent, _ = make(max_seconds=3)
        await listener.start("hold")
        mic.feed(5.0, loud=True)
        await settle(listener)
        assert sent and sent[0][1]["end"] == "max_seconds"
        assert sent[0][1]["heard_s"] == pytest.approx(3.0, abs=0.05)

    asyncio.run(run())


def test_filler_is_not_sent() -> None:
    async def run() -> None:
        listener, mic, _, sent, events = make(text="えーと")
        await listener.start("toggle")
        mic.feed(1.0, loud=True)
        mic.feed(1.0, loud=False)
        await settle(listener)
        assert sent == []
        assert "empty" in states(events)

    asyncio.run(run())


def test_replacement_applied_before_sending() -> None:
    async def run() -> None:
        listener, mic, _, sent, _ = make(text="エバ、おはよう", replace={"エバ": "エヴァ"})
        await listener.start("hold")
        mic.feed(1.0, loud=True)
        await listener.stop()
        await settle(listener)
        assert sent[0][0] == "エヴァ、おはよう"

    asyncio.run(run())


def test_cancel_discards() -> None:
    async def run() -> None:
        listener, mic, engine, sent, events = make()
        await listener.start("hold")
        mic.feed(1.0, loud=True)
        await listener.cancel()
        await settle(listener)
        assert sent == [] and engine.heard == [] and mic.closed == 1
        assert states(events)[-1] == "idle"

    asyncio.run(run())


def test_without_detector_toggle_needs_second_press() -> None:
    # sherpa-onnx の VAD が無い PC: トグルは自動で終わらない(もう一度押して終える)
    async def run() -> None:
        listener, mic, _, sent, _ = make(detector=False)
        await listener.start("toggle")
        mic.feed(1.0, loud=True)
        mic.feed(10.0, loud=False)
        assert listener.state == "listening"
        await listener.stop()
        await settle(listener)
        assert sent

    asyncio.run(run())


def test_start_twice_is_noop_and_missing_model_errors() -> None:
    async def run() -> None:
        listener, mic, engine, _, _ = make()
        await listener.start("toggle")
        assert (await listener.start("hold"))["mode"] == "toggle"
        assert mic.opened == 1
        await listener.cancel()
        engine.installed = False
        with pytest.raises(STTUnavailableError):
            await listener.start("toggle")

    asyncio.run(run())


def test_unload_after_idle_minutes() -> None:
    async def run() -> None:
        listener, mic, engine, _, _ = make(keep_loaded_minutes=0.001)  # 0.06秒
        await listener.start("hold")
        mic.feed(0.5, loud=True)
        await listener.stop()
        await settle(listener)
        await asyncio.sleep(0.15)
        assert engine.unloaded == 1

    asyncio.run(run())


class FakeLLM:
    def __init__(self) -> None:
        self.seen: list[list[dict[str, str]]] = []  # 受け取った messages(送った文を確かめる)

    async def stream_chat(self, messages: Any, *, model: Any = None) -> Any:
        self.seen.append(list(messages))
        yield "はい、マスター。"

    async def is_reachable(self) -> bool:
        return False


def test_voice_turn_goes_to_chat_and_timings(tmp_path: Path) -> None:
    """聞き取った文がチャットのターンになり、観測ログに聞き取りの時間が残る。"""

    async def run() -> None:
        mic = FakeMic()
        app = create_app(
            Settings.load(tmp_path),
            "t",
            llm=FakeLLM(),
            # 「調べて」だと検索が動くので、ふつうの挨拶にする
            stt=FakeSTT("おはよう、エヴァ"),
            stt_mic=lambda: mic,
            stt_detector=lambda: FakeDetector(),
        )
        listener: VoiceListener = app.state.listener
        await listener.start("toggle")
        mic.feed(1.0, loud=True)
        mic.feed(1.0, loud=False)
        await listener.wait_idle()
        await app.state.chat.wait_idle()
        sid = app.state.chat.current_session()
        msgs = app.state.store.history(sid)
        assert [m["role"] for m in msgs][-2:] == ["user", "assistant"]
        assert msgs[-2]["content"] == "おはよう、エヴァ"
        timings = app.state.store.recent_timings(1)[0]["timings"]
        assert timings["spans"]["stt"] == 420
        assert timings["input"] == "voice"
        assert timings["stt"]["end"] == "silence"
        await listener.aclose()

    asyncio.run(run())


def test_short_press_switches_to_toggle_and_ends_by_silence() -> None:
    """キーを短く押して離した: hold で聞き始め、toggle に変えたあと黙ると自動で終わる。"""

    async def run() -> None:
        listener, mic, _, sent, _ = make()
        await listener.start("hold")
        mic.feed(0.2, loud=False)
        assert (await listener.set_mode("toggle"))["mode"] == "toggle"
        mic.feed(1.0, loud=True)
        mic.feed(1.0, loud=False)
        await settle(listener)
        assert sent and sent[0][1]["end"] == "silence"

    asyncio.run(run())


def test_level_moves_even_when_mic_is_quiet() -> None:
    """マイクの音が最大の 0.5% ほどしかなくても、音量の目盛りが振れる(2026-12-15 実機の不具合)。"""

    async def run() -> None:
        listener, mic, _, _, events = make()
        await listener.start("hold")
        assert mic.on_chunk is not None
        quiet = array("h", [160 if i % 2 else -160 for i in range(BLOCK)]).tobytes()
        for _ in range(10):
            mic.on_chunk(quiet)
        await listener.cancel()
        await settle(listener)
        levels = [e["level"] for e in events if e["state"] == "level"]
        assert levels and max(levels) >= 0.9

    asyncio.run(run())


def test_listening_interrupts_eva_voice(tmp_path: Path) -> None:
    """話しかけたら、エヴァの読み上げの残りを捨てる(ターン番号が進む)。"""

    async def run() -> None:
        mic = FakeMic()
        app = create_app(
            Settings.load(tmp_path),
            "t",
            llm=FakeLLM(),
            stt=FakeSTT(),
            stt_mic=lambda: mic,
            stt_detector=lambda: FakeDetector(),
        )
        before = app.state.speech._turn
        await app.state.listener.start("hold")
        assert app.state.speech._turn == before + 1
        await app.state.listener.cancel()
        await app.state.listener.aclose()

    asyncio.run(run())


# ---------- PR4: 歯車「声で話す」とマイクテスト ----------


class MemKV:
    """DB の kv の代わり(get_state / set_state だけ)。"""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def get_state(self, key: str) -> str | None:
        return self.data.get(key)

    def set_state(self, key: str, value: str) -> None:
        self.data[key] = value


def with_prefs(listener: VoiceListener, **values: Any) -> VoicePrefs:
    prefs = VoicePrefs(MemKV(), dict(DEFAULTS["stt"]))
    prefs.update(values)
    listener._prefs = prefs
    return prefs


def test_mic_test_does_not_send_or_interrupt() -> None:
    """マイクテスト(send=False): 文を知らせるだけ。チャットへ送らず、エヴァの声も止めない。"""

    async def run() -> None:
        listener, mic, _, sent, events = make()
        interrupted: list[int] = []
        listener._on_start = lambda: interrupted.append(1)
        await listener.start("toggle", send=False)
        mic.feed(1.0, loud=True)
        mic.feed(1.0, loud=False)
        await settle(listener)
        assert sent == [] and interrupted == []
        text = [e for e in events if e["state"] == "text"][0]
        assert text["sent"] is False and text["test"] is True
        assert text["text"] == "明日の天気を調べて"

    asyncio.run(run())


def test_confirm_before_send_keeps_text_for_screen() -> None:
    """「送る前に確かめる」: 送らずに文だけ知らせる(画面が入力欄に入れる)。"""

    async def run() -> None:
        listener, mic, _, sent, events = make()
        with_prefs(listener, confirm=True)
        await listener.start("toggle")
        mic.feed(1.0, loud=True)
        mic.feed(1.0, loud=False)
        await settle(listener)
        assert sent == []
        text = [e for e in events if e["state"] == "text"][0]
        assert text["sent"] is False and text["test"] is False

    asyncio.run(run())


def test_sent_text_carries_session_and_disabled_refuses() -> None:
    """送ったら会話の ID を知らせる(画面が渡した会話に続ける)。オフなら聞き始めで断る。"""

    async def run() -> None:
        listener, mic, _, sent, events = make()
        await listener.start("hold", session_id="s-screen")
        mic.feed(1.0, loud=True)
        await listener.stop()
        await settle(listener)
        text = [e for e in events if e["state"] == "text"][0]
        assert text["sent"] is True and text["session_id"] == "s-screen"
        assert len(sent) == 1

        with_prefs(listener, enabled=False)
        with pytest.raises(STTUnavailableError, match="オフ"):
            await listener.start("toggle")
        # マイクテストはオフでも試せる(歯車でマイクを選ぶため)
        await listener.start("toggle", send=False)
        await listener.cancel()

    asyncio.run(run())


def test_prefs_validate_and_mic_fallback() -> None:
    prefs = VoicePrefs(MemKV(), {"mic_device": 3})
    assert prefs.to_json() == {
        "enabled": True,
        "confirm": False,
        "conversation": False,
        "mic_device": 3,
    }
    prefs.update({"mic_device": 1, "confirm": True})
    assert prefs.mic_device() == 1 and prefs.confirm()
    prefs.update({"mic_device": None})  # Windows の既定に戻す(config の値より優先)
    assert prefs.mic_device() is None
    prefs.update({"mic_device": "USB"})
    assert prefs.mic_device() == "USB"
    for bad in ({"mic_device": -1}, {"mic_device": True}, {"color": "red"}):
        with pytest.raises(ValueError):
            prefs.update(bad)


def test_settings_api(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    app = create_app(Settings.load(tmp_path), "t", llm=FakeLLM(), stt=FakeSTT())
    with TestClient(app) as c:
        h = {"X-Sentinel-Token": "t"}
        assert c.get("/v1/stt/settings", headers=h).json()["enabled"] is True
        r = c.patch("/v1/stt/settings", headers=h, json={"confirm": True, "mic_device": 2})
        assert r.json() == {
            "enabled": True,
            "confirm": True,
            "conversation": False,
            "mic_device": 2,
        }
        assert c.get("/v1/stt", headers=h).json()["settings"]["confirm"] is True
        assert c.patch("/v1/stt/settings", headers=h, json={"x": 1}).status_code == 400


def test_voice_turn_tells_llm_it_may_be_misheard(tmp_path: Path) -> None:
    """声のターンだけ「聞き違いがあるかも・変なら聞き返す」を system に添える(PR5)。"""
    from sentinel_core.stt.textfix import VOICE_SYSTEM_NOTE

    async def run() -> None:
        mic = FakeMic()
        llm = FakeLLM()
        app = create_app(
            Settings.load(tmp_path),
            "t",
            llm=llm,
            stt=FakeSTT("テストテスト聞こえますか"),
            stt_mic=lambda: mic,
            stt_detector=lambda: FakeDetector(),
        )
        listener: VoiceListener = app.state.listener
        await listener.start("toggle")
        mic.feed(1.0, loud=True)
        mic.feed(1.0, loud=False)
        await listener.wait_idle()
        await app.state.chat.wait_idle()
        system = [m["content"] for m in llm.seen[-1] if m["role"] == "system"]
        assert system and VOICE_SYSTEM_NOTE in system[0]
        # 入力欄から打ったターンには付けない
        app.state.chat.start_turn(content="こんにちは")
        await app.state.chat.wait_idle()
        system = [m["content"] for m in llm.seen[-1] if m["role"] == "system"]
        assert all(VOICE_SYSTEM_NOTE not in s for s in system)
        await listener.aclose()

    asyncio.run(run())


def test_quick_release_without_speech_is_dropped_quietly() -> None:
    """キーをすぐ離した(話し声なし・1秒未満): 文字にせず、「聞き取れません」も出さない。"""

    async def run() -> None:
        listener, mic, engine, sent, events = make()
        await listener.start("hold")
        mic.feed(0.4, loud=False)
        await listener.stop()
        await settle(listener)
        assert sent == [] and engine.heard == []
        assert [e for e in events if e["state"] == "idle"][-1]["reason"] == "too_short"
        assert not any(e["state"] == "empty" for e in events)

    asyncio.run(run())


def test_follow_listen_marks_events_and_conversation_setting() -> None:
    """会話モードで画面が聞き始めた回は、知らせに follow が付く(画面が案内を出し分ける)。"""

    async def run() -> None:
        listener, mic, _, _, events = make(no_speech_timeout_s=1)
        prefs = with_prefs(listener, conversation=True)
        assert prefs.conversation()
        await listener.start("toggle", follow=True)
        mic.feed(1.2, loud=False)  # 話さない → 取りやめ
        await settle(listener)
        idle = [e for e in events if e["state"] == "idle"][-1]
        assert idle["reason"] == "no_speech" and idle["follow"] is True
        # 次のふつうの回には付かない
        events.clear()
        await listener.start("toggle")
        await listener.cancel()
        await settle(listener)
        assert all("follow" not in e for e in events)

    asyncio.run(run())
