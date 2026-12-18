"""音声入力(STT、ADR 0125 PR1): 聞き取りの整え方・CER・WAV の読み方・API。

本物のモデル(数百MB)は使わない。API は決まった文字を返す FakeSTT で確かめる。
本物のモデルでの確かめは scripts/setup_stt.py の「試しに聞き取る」と bench_stt.py で行う。
"""

from __future__ import annotations

import asyncio
import io
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.settings import Settings
from sentinel_core.stt.audio import normalize_gain, peak_ratio, read_wav, to_wav
from sentinel_core.stt.base import Audio, STTUnavailableError, Transcript
from sentinel_core.stt.cer import cer, edit_distance, normalize, total_cer
from sentinel_core.stt.factory import make_stt_engine
from sentinel_core.stt.models import MODELS, is_installed, model_dir
from sentinel_core.stt.sherpa_engine import SherpaOnnxEngine
from sentinel_core.stt.textfix import apply_replacements, clean_transcript, hotwords_from

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}


def make_wav(seconds: float, rate: int = 16000, channels: int = 1, width: int = 2) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(b"\x00" * width * channels * int(seconds * rate))
    return buf.getvalue()


# ---------- 聞き取った文字を整える ----------


def test_clean_keeps_normal_text() -> None:
    assert clean_transcript("  明日の天気を調べて。 ") == "明日の天気を調べて。"


@pytest.mark.parametrize("text", ["", "  ", "。", "えー", "えーーー", "えーと…", "あのー、", "ん"])
def test_clean_drops_empty_and_fillers(text: str) -> None:
    assert clean_transcript(text) is None


def test_clean_keeps_short_replies() -> None:
    # 「うん」「はい」は返事として意味があるので捨てない
    assert clean_transcript("うん") == "うん"
    assert clean_transcript("はい。") == "はい。"


def test_clean_drops_known_hallucinations() -> None:
    assert clean_transcript("ご視聴ありがとうございました。") is None
    # 決まり文句が文の一部なら捨てない(本当に言ったのかもしれない)
    assert clean_transcript("動画の最後にご視聴ありがとうございましたって言うよね") is not None
    assert clean_transcript("おやすみ", drop_phrases=["おやすみ"]) is None


def test_replacements_longest_first() -> None:
    fixed = apply_replacements(
        "エバとエバンジェリン", {"エバ": "エヴァ", "エバンジェリン": "エヴァンジェリン"}
    )
    assert fixed == "エヴァとエヴァンジェリン"
    assert clean_transcript("エバ、おはよう", {"エバ": "エヴァ"}) == "エヴァ、おはよう"


def test_hotwords_unique() -> None:
    assert hotwords_from({"エバ": "エヴァ", "えば": "エヴァ"}, ["マスター", " エヴァ "]) == [
        "エヴァ",
        "マスター",
    ]


# ---------- CER ----------


def test_cer_basics() -> None:
    assert edit_distance("abc", "abc") == 0
    assert edit_distance("abc", "axc") == 1
    assert edit_distance("abc", "ab") == 1
    assert cer("明日の天気", "明日の天気") == 0.0
    assert cer("明日の天気", "明日の電気") == pytest.approx(1 / 5)
    # 句読点・空白・全角半角の違いは数えない
    assert cer("ＳＥＮＴＩＮＥＬ、起動。", "sentinel 起動") == 0.0
    assert normalize("Ａ。b") == "ab"
    assert cer("", "") == 0.0
    assert cer("", "何か") == 1.0


def test_cer_kanji_numbers() -> None:
    from sentinel_core.stt.cer import kanji_to_digits

    assert kanji_to_digits("十二月二十四日") == "12月24日"
    assert kanji_to_digits("三千五百円と二万五千") == "3500円と25000"
    assert kanji_to_digits("一二三") == "123"
    # 書き方が違うだけなら誤りにしない
    assert cer("十五分後に声をかけて。", "15分後に声をかけて") == 0.0
    assert cer("三十分だけ休むね", "30 分だけ休むね") == 0.0


def test_total_cer_weights_by_length() -> None:
    # 誤りの合計(1) ÷ 正解の文字数の合計(10)。文ごとの平均(0.1)と同じになる例と違う例
    assert total_cer([("あいうえお", "あいうえお"), ("かきくけこ", "かきくけご")]) == pytest.approx(
        0.1
    )
    assert total_cer(
        [("あ", "い"), ("かきくけこさしすせそ", "かきくけこさしすせそ")]
    ) == pytest.approx(1 / 11)


# ---------- WAV ----------


def test_read_wav_mono16() -> None:
    audio = read_wav(make_wav(0.5))
    assert audio.sample_rate == 16000
    assert audio.seconds == pytest.approx(0.5)
    assert read_wav(to_wav(audio)) == audio


def test_read_wav_stereo_and_8bit() -> None:
    stereo = read_wav(make_wav(0.25, rate=44100, channels=2))
    assert stereo.seconds == pytest.approx(0.25, abs=0.001)
    eight = read_wav(make_wav(0.1, width=1))
    assert eight.seconds == pytest.approx(0.1, abs=0.001)


def _tone(amplitude: int, n: int = 1600) -> Audio:
    from array import array

    return Audio(
        pcm=array("h", [amplitude if i % 2 else -amplitude for i in range(n)]).tobytes(),
        sample_rate=16000,
    )


def test_normalize_gain_lifts_quiet_audio() -> None:
    quiet = _tone(300)  # 実機の録音と同じくらい(最大の 1% ほど)
    assert peak_ratio(quiet) == pytest.approx(300 / 32768)
    # 30 倍まで持ち上げる(最大の 27% ほど。VAD とモデルが十分に拾える大きさ)
    assert peak_ratio(normalize_gain(quiet)) == pytest.approx(9000 / 32768, abs=0.001)
    # 少し小さいだけなら、最大の 5 割にそろえる
    assert peak_ratio(normalize_gain(_tone(3000))) == pytest.approx(0.5, abs=0.01)
    # もともと大きい音は小さくしない
    big = _tone(30000)
    assert normalize_gain(big) == big
    # 無音同然の音は 30 倍まで(雑音をうるさくしない)
    tiny = _tone(10)
    assert peak_ratio(normalize_gain(tiny)) == pytest.approx(300 / 32768, abs=0.001)
    assert normalize_gain(Audio(pcm=b"", sample_rate=16000)).pcm == b""


def test_read_wav_rejects_garbage() -> None:
    with pytest.raises(STTUnavailableError):
        read_wav(b"not a wav")


# ---------- モデルとエンジン ----------


def test_models_catalog() -> None:
    assert "qwen3-asr-0.6b" in MODELS
    for spec in MODELS.values():
        assert spec.kind in {"qwen3_asr", "sense_voice", "whisper"}
        assert spec.files


def test_is_installed(tmp_path: Path) -> None:
    spec = MODELS["sense-voice"]
    assert not is_installed(tmp_path, spec)
    d = model_dir(tmp_path, spec)
    d.mkdir(parents=True)
    for f in spec.files.values():
        (d / f).write_text("x")
    assert is_installed(tmp_path, spec)


def test_factory(tmp_path: Path) -> None:
    assert make_stt_engine({"engine": "none"}, tmp_path) is None
    assert make_stt_engine({"engine": "sherpa_onnx", "model": "nope"}, tmp_path) is None
    engine = make_stt_engine(
        {"engine": "sherpa_onnx", "model": "qwen3-asr-0.6b", "replace": {"エバ": "エヴァ"}},
        tmp_path,
    )
    assert isinstance(engine, SherpaOnnxEngine)
    assert engine.base_dir == tmp_path / "stt"
    assert engine.hotwords == ["エヴァ"]
    assert not engine.is_installed()
    assert not engine.loaded


def test_engine_without_model_says_how_to_install(tmp_path: Path) -> None:
    engine = SherpaOnnxEngine(tmp_path, MODELS["qwen3-asr-0.6b"])
    with pytest.raises(STTUnavailableError):
        asyncio.run(engine.transcribe(read_wav(make_wav(0.2))))


# ---------- API ----------


class FakeSTT:
    """決まった文字を返す偽のエンジン。"""

    name = "fake"
    model = "fake-model"

    def __init__(self, text: str = "明日の天気を調べて") -> None:
        self.text = text
        self._loaded = False
        self.calls: list[Audio] = []

    def is_installed(self) -> bool:
        return True

    @property
    def loaded(self) -> bool:
        return self._loaded

    async def transcribe(self, audio: Audio) -> Transcript:
        self.calls.append(audio)
        load_ms = 0 if self._loaded else 1200
        self._loaded = True
        return Transcript(
            text=self.text, audio_seconds=audio.seconds, elapsed_ms=30, load_ms=load_ms
        )

    async def unload(self) -> None:
        self._loaded = False


def _client(tmp_path: Path, stt: FakeSTT, cfg: dict[str, object] | None = None) -> TestClient:
    settings = Settings.load(tmp_path)
    if cfg:
        settings.data["stt"].update(cfg)
    return TestClient(create_app(settings, TOKEN, stt=stt))


def test_api_status_and_transcribe(tmp_path: Path) -> None:
    fake = FakeSTT("エバ、明日の天気を調べて")
    with _client(tmp_path, fake, {"replace": {"エバ": "エヴァ"}}) as c:
        st = c.get("/v1/stt", headers=H).json()
        assert st == {
            "engine": "fake",
            "model": "fake-model",
            "installed": True,
            "loaded": False,
            "state": "idle",
            "mode": None,
            "settings": {
                "enabled": True,
                "confirm": False,
                "conversation": False,
                "mic_device": None,
            },
        }
        r = c.post("/v1/stt/transcribe", headers=H, content=make_wav(1.0))
        assert r.status_code == 200
        body = r.json()
        assert body["raw_text"] == "エバ、明日の天気を調べて"
        assert body["text"] == "エヴァ、明日の天気を調べて"
        assert body["audio_seconds"] == pytest.approx(1.0)
        assert body["load_ms"] == 1200
        assert c.get("/v1/stt", headers=H).json()["loaded"] is True
    # 閉じるときにモデルを外す
    assert fake.loaded is False


def test_api_drops_filler(tmp_path: Path) -> None:
    with _client(tmp_path, FakeSTT("えーと")) as c:
        body = c.post("/v1/stt/transcribe", headers=H, content=make_wav(0.5)).json()
        assert body["raw_text"] == "えーと"
        assert body["text"] is None


def test_api_errors(tmp_path: Path) -> None:
    with _client(tmp_path, FakeSTT()) as c:
        assert c.post("/v1/stt/transcribe", headers=H, content=b"").status_code == 400
        assert c.post("/v1/stt/transcribe", headers=H, content=b"junk").status_code == 503
        # トークンが無ければ断る
        assert c.post("/v1/stt/transcribe", content=make_wav(0.1)).status_code in (401, 403)


def test_api_when_off(tmp_path: Path) -> None:
    settings = Settings.load(tmp_path)
    settings.data["stt"]["engine"] = "none"
    with TestClient(create_app(settings, TOKEN)) as c:
        assert c.get("/v1/stt", headers=H).json()["engine"] is None
        assert c.post("/v1/stt/transcribe", headers=H, content=make_wav(0.1)).status_code == 503
