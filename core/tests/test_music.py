"""音楽の道具(ADR 0133)のテスト。Windows の部品は、同じ形のにせ物に差し替える。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from sentinel_core.tools import music
from sentinel_core.tools.base import ToolContext
from sentinel_core.tools.music import ControlTool, NowPlayingTool, Track, WindowsMedia, app_name
from sentinel_core.tools.setup import build_registry

PLAYING, PAUSED = 4, 5


class FakeSession:
    """Windows が返す「再生中のアプリ」1つのにせ物。"""

    def __init__(self, app: str, titles: list[str], status: int = PLAYING, can_next=True) -> None:
        self.source_app_user_model_id = app
        self.titles = titles
        self.status = status
        self.can_next = can_next
        self.sent: list[str] = []

    def get_playback_info(self) -> Any:
        controls = SimpleNamespace(
            is_play_enabled=self.status != PLAYING,
            is_pause_enabled=self.status == PLAYING,
            is_next_enabled=self.can_next,
            is_previous_enabled=True,
        )
        return SimpleNamespace(playback_status=self.status, controls=controls)

    async def try_get_media_properties_async(self) -> Any:
        return SimpleNamespace(title=self.titles[0], artist="歌い手")

    async def _did(self, name: str) -> bool:
        self.sent.append(name)
        return True

    async def try_play_async(self) -> bool:
        return await self._did("play")

    async def try_pause_async(self) -> bool:
        return await self._did("pause")

    async def try_skip_next_async(self) -> bool:
        if len(self.titles) > 1:
            self.titles.pop(0)
        return await self._did("next")

    async def try_skip_previous_async(self) -> bool:
        return await self._did("previous")


def _player(monkeypatch: pytest.MonkeyPatch, *sessions: FakeSession, current: int = 0):
    class Manager:
        @staticmethod
        async def request_async() -> Any:
            return SimpleNamespace(
                get_sessions=lambda: list(sessions),
                get_current_session=lambda: sessions[current] if sessions else None,
            )

    api = SimpleNamespace(
        GlobalSystemMediaTransportControlsSessionManager=Manager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus=SimpleNamespace(PLAYING=PLAYING),
    )
    monkeypatch.setattr(music.importlib, "import_module", lambda name: api)
    return WindowsMedia()


def _control(player: Any, word: str):
    tool = ControlTool(player, change_wait_sec=0)
    return asyncio.run(tool.run({"action": word}, ToolContext()))


def _now(player: Any):
    return asyncio.run(NowPlayingTool(player).run({}, ToolContext()))


def test_app_name():
    assert app_name("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify") == "Spotify"
    assert app_name("chrome.exe") == "chrome"
    assert app_name("C:\\Apps\\foobar2000.exe") == "foobar2000"


def test_now_playing_prefers_the_app_that_is_playing(monkeypatch):
    paused = FakeSession("chrome.exe", ["止めた動画"], PAUSED)
    playing = FakeSession("Spotify.exe", ["夜の曲"])
    result = _now(_player(monkeypatch, paused, playing))
    assert result.data["曲名"] == "夜の曲" and result.data["状態"] == "再生中"
    assert result.external  # 曲名は他人が書いた文なので、資料として扱う
    assert "夜の曲" not in str(result.summary)


def test_eva_herself_is_not_a_music_app(monkeypatch):
    eva = FakeSession("SENTINEL.exe", ["声"])
    assert _now(_player(monkeypatch, eva)).data == {"text": music.NOTHING}
    result = _control(_player(monkeypatch, eva), "一時停止")
    assert not result.ok and result.error == music.NOTHING and eva.sent == []


def test_next_reports_the_new_title(monkeypatch):
    s = FakeSession("Spotify.exe", ["一曲目", "二曲目"])
    result = _control(_player(monkeypatch, s), "次の曲")
    assert result.ok and result.data["曲名"] == "二曲目" and s.sent == ["next"]


def test_next_does_not_claim_the_old_title(monkeypatch):
    """曲名が変わったと確かめられないときは、古い曲名を次の曲として伝えない。"""
    s = FakeSession("Spotify.exe", ["一曲目"])
    result = _control(_player(monkeypatch, s), "次の曲")
    assert result.ok and "一曲目" not in str(result.data)


def test_pause_play_and_already_done(monkeypatch):
    s = FakeSession("Spotify.exe", ["曲"])
    result = _control(_player(monkeypatch, s), "一時停止")
    assert result.data["状態"] == "止まっている" and s.sent == ["pause"]
    # もう鳴っているときの「再生」は、失敗にせず何もしない
    assert _control(_player(monkeypatch, s), "再生").ok and s.sent == ["pause"]


def test_unsupported_action_says_so(monkeypatch):
    s = FakeSession("chrome.exe", ["動画"], can_next=False)
    result = _control(_player(monkeypatch, s), "次の曲")
    assert not result.ok and "受け付けて" in (result.error or "") and s.sent == []


def test_stuck_or_broken_app_becomes_a_japanese_reason(monkeypatch):
    monkeypatch.setattr(music, "TIMEOUT_SEC", 0.01)

    class Stuck:
        async def now(self) -> Track | None:
            await asyncio.sleep(1)
            return None

    class Broken:
        async def now(self) -> Track | None:
            raise OSError("RPC failed")

    assert _now(Stuck()).error == "音楽のアプリから返事がありませんでした"
    assert _now(Broken()).error == "音楽のアプリにうまくつながりませんでした"


def test_registered_only_when_available(monkeypatch):
    ids = {s.id for s in build_registry({}, None).specs()}
    assert not any(i.startswith("music.") for i in ids)
    player = _player(monkeypatch, FakeSession("Spotify.exe", ["曲"]))
    monkeypatch.undo()
    ids = {s.id for s in build_registry({}, None, player=player).specs()}
    assert {"music.control", "music.now_playing"} <= ids
    monkeypatch.setattr(music.sys, "platform", "linux")
    assert music.make_player() is None
