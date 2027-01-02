"""音楽の道具(ADR 0133)。今この PC で鳴っている曲を調べ、再生・停止・曲送りをする。

Windows の「メディアの操作」(キーボードの再生キーや、音量の上に出る小窓と同じ仕組み)を使う。
Spotify でもブラウザの YouTube でも、この仕組みに対応したアプリならどれでも同じように動く。
アプリごとのログインや登録は要らない。曲名で選んで流すことはできない。

Windows でない PC や部品(winrt)が無いときは、道具を登録しない(音楽の話をしても何も変わらない)。
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import sys
import time
from dataclasses import dataclass
from typing import Any, Protocol

from sentinel_core.tools.base import ApprovalLevel, Risk, ToolContext, ToolResult, ToolSpec

log = logging.getLogger("sentinel.tools.music")

# 道具の引数(日本語)→ 中で使う名前。小さいモデルが選びやすいよう、言葉そのものを選ばせる
ACTIONS = {"再生": "play", "一時停止": "pause", "次の曲": "next", "前の曲": "previous"}
# Windows への問い合わせを待つ最長の秒数(固まったアプリに会話を止められないように)
TIMEOUT_SEC = 3.0
# 曲を送ったあと、新しい曲名に変わるのを待つ最長の秒数と、見に行く間隔
CHANGE_WAIT_SEC = 1.5
CHANGE_POLL_SEC = 0.25

NOTHING = "音楽を流しているアプリが見つかりません"


@dataclass(frozen=True)
class Track:
    """鳴っている(または止めてある)曲。title は空のことがある(曲名を出さないアプリ)。"""

    title: str
    artist: str
    app: str
    playing: bool


class MediaError(Exception):
    """操作できなかった。文はそのままエヴァのセリフに入る(日本語で書く)。"""


class MediaPlayer(Protocol):
    """音楽の操作の窓口。テストではにせ物に差し替える。"""

    async def now(self) -> Track | None: ...

    async def send(self, action: str) -> None: ...


def app_name(source_id: str) -> str:
    """Windows が返すアプリの id を、話せる名前に縮める。

    例: 「SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify」→「Spotify」、「chrome.exe」→「chrome」
    """
    name = source_id.rsplit("!", 1)[-1].rsplit("\\", 1)[-1]
    return name[:-4] if name.lower().endswith(".exe") else name


class WindowsMedia:
    """Windows のメディアの操作(Windows.Media.Control)を使う本物の窓口。"""

    def __init__(self) -> None:
        # Windows だけの部品なので、import は使うときに行う(ほかの OS でも読み込めるように)
        self._api: Any = importlib.import_module("winrt.windows.media.control")
        self._status: Any = self._api.GlobalSystemMediaTransportControlsSessionPlaybackStatus

    def _playing(self, session: Any) -> bool:
        return bool(session.get_playback_info().playback_status == self._status.PLAYING)

    async def _session(self) -> Any | None:
        """操作する相手を選ぶ。鳴っているものを優先し、無ければ Windows が選んだもの。"""
        manager = await self._api.GlobalSystemMediaTransportControlsSessionManager.request_async()
        # エヴァ自身の声が「再生中のアプリ」に見えることがあるので、自分は外す
        sessions = [
            s
            for s in manager.get_sessions()
            if "sentinel" not in str(s.source_app_user_model_id).lower()
        ]
        current = manager.get_current_session()
        current_id = current.source_app_user_model_id if current is not None else None
        # 並べ替え: 鳴っているか → Windows が「今の相手」と思っているか
        sessions.sort(
            key=lambda s: (self._playing(s), s.source_app_user_model_id == current_id),
            reverse=True,
        )
        return sessions[0] if sessions else None

    async def now(self) -> Track | None:
        session = await self._session()
        if session is None:
            return None
        props = await session.try_get_media_properties_async()
        return Track(
            title=str(props.title or "") if props is not None else "",
            artist=str(props.artist or "") if props is not None else "",
            app=app_name(str(session.source_app_user_model_id)),
            playing=self._playing(session),
        )

    async def send(self, action: str) -> None:
        session = await self._session()
        if session is None:
            raise MediaError(NOTHING)
        # アプリが受け付けない操作(1本だけの動画で「次の曲」など)は、送る前に分かる
        can = session.get_playback_info().controls
        allowed, call = {
            "play": (can.is_play_enabled, session.try_play_async),
            "pause": (can.is_pause_enabled, session.try_pause_async),
            "next": (can.is_next_enabled, session.try_skip_next_async),
            "previous": (can.is_previous_enabled, session.try_skip_previous_async),
        }[action]
        playing = self._playing(session)
        if (action == "play" and playing) or (action == "pause" and not playing):
            return  # もうその状態になっている。アプリは受け付けないが、失敗ではない
        if not allowed or not await call():
            raise MediaError("今のアプリでは、その操作を受け付けてもらえませんでした")


def make_player() -> MediaPlayer | None:
    """この PC で使える窓口を作る。使えなければ None(道具を登録しない)。"""
    if sys.platform != "win32":
        return None
    try:
        return WindowsMedia()
    except Exception:  # 部品が無い・古い Windows など。音楽が使えないだけで、コアは動かす
        log.warning("音楽の操作の部品を読み込めませんでした(音楽の道具は使えません)", exc_info=True)
        return None


CONTROL_SPEC = ToolSpec(
    id="music.control",
    description=(
        "今流れている音楽や動画を操作する(再生・一時停止・次の曲・前の曲)。"
        "曲名やアーティストを選んで流すことはできない"
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": list(ACTIONS),
                "description": (
                    "操作。「止めて」は一時停止、「流して」「続き」は再生、「飛ばして」は次の曲"
                ),
            }
        },
        "required": ["action"],
    },
    # 何かを失う操作ではなく、すぐ戻せるので、既定では聞かない(歯車で変えられる)
    risk=Risk.WRITE,
    approval=ApprovalLevel.NEVER,
    summary="音楽を操作します({action})",
)
NOW_SPEC = ToolSpec(
    id="music.now_playing",
    description="今流れている曲の名前とアーティストを調べる",
    parameters={"type": "object", "properties": {}},
    summary="今流れている曲を調べます",
)


def _describe(track: Track) -> dict[str, Any]:
    """返事の材料。曲名が無いアプリでは、無いとはっきり書く(作り話をさせない)。"""
    return {
        "曲名": track.title or "(アプリが曲名を出していない)",
        "アーティスト": track.artist or "(不明)",
        "アプリ": track.app,
        "状態": "再生中" if track.playing else "止まっている",
    }


async def _ask(call: Any) -> Any:
    """Windows への問い合わせを1回待つ。時間切れと中の失敗は、話せる日本語の理由に直す。"""
    try:
        return await asyncio.wait_for(call, TIMEOUT_SEC)
    except MediaError:
        raise
    except TimeoutError as e:
        raise MediaError("音楽のアプリから返事がありませんでした") from e
    except Exception as e:
        log.exception("音楽の操作に失敗しました")
        raise MediaError("音楽のアプリにうまくつながりませんでした") from e


class NowPlayingTool:
    def __init__(self, player: MediaPlayer) -> None:
        self._player = player

    @property
    def spec(self) -> ToolSpec:
        return NOW_SPEC

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        try:
            track = await _ask(self._player.now())
        except MediaError as e:
            return ToolResult(ok=False, error=str(e))
        if track is None:
            # 何も鳴っていないのは失敗ではなく、答え
            return ToolResult(ok=True, data={"text": NOTHING}, summary={"found": False})
        # 曲名は動画の題名など、他人が書いた文。資料として扱う(external)
        return ToolResult(ok=True, data=_describe(track), summary={"app": track.app}, external=True)


class ControlTool:
    def __init__(self, player: MediaPlayer, *, change_wait_sec: float = CHANGE_WAIT_SEC) -> None:
        self._player = player
        self._change_wait_sec = change_wait_sec

    @property
    def spec(self) -> ToolSpec:
        return CONTROL_SPEC

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        word = str(args.get("action") or "")
        action = ACTIONS.get(word)
        if action is None:
            return ToolResult(ok=False, error="その操作はできません")
        try:
            before = await _ask(self._player.now())
            if before is None:
                raise MediaError(NOTHING)
            await _ask(self._player.send(action))
            after = await self._after(action, before)
        except MediaError as e:
            return ToolResult(ok=False, error=str(e), summary={"action": action})
        return ToolResult(
            ok=True,
            data={"操作": f"{word}をしました", **_describe(after)},
            summary={"action": action, "app": after.app},
            external=True,
        )

    async def _after(self, action: str, before: Track) -> Track:
        """操作したあとの曲。曲送りのあとは曲名が変わるまで少し遅れるので、変わるのを待つ。"""
        if action in ("play", "pause"):
            # 操作は受け付けられている。状態の反映は遅れるので、読み直さずに決める
            return Track(before.title, before.artist, before.app, playing=action == "play")
        deadline = time.monotonic() + self._change_wait_sec
        while True:
            track: Track | None = await _ask(self._player.now())
            if track is not None and track.title and track.title != before.title:
                return track
            if time.monotonic() >= deadline:
                # 変わったと確かめられなければ、古い曲名を「次の曲」として言わせない
                return Track("", "", before.app, playing=True)
            await asyncio.sleep(CHANGE_POLL_SEC)


def music_tools(player: MediaPlayer) -> list[NowPlayingTool | ControlTool]:
    return [ControlTool(player), NowPlayingTool(player)]
