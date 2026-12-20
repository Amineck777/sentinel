"""起動の進み具合と、エヴァの先読み(ウォームアップ)。設計: 起動画面 設計 v0.1(ADR 0127)。

アプリを起動してから話せるようになるまでの間、シェルは起動画面を出して GET /v1/system/startup を
見に来る。ここでは、その画面に出す3つの段階を持つ。

  1. core   … コアが起きた。この窓口が答えられた時点で済んでいるので、最初から「済み」
  2. memory … データベースを開き、記憶の係が動き出した(lifespan の始まりで「済み」にする)
  3. eva    … エヴァを起こす。LLM のモデルを GPU に読み込ませ、人格の文まで先に読ませる。
               声のモデル(VOICEVOX CORE)も同時に読み込んでおく

なぜ先読みするか: これまで LLM のモデルは最初の返事のときに初めて読み込まれ、そこで数秒待たされた。
起動画面を見ている間に読み込んでおけば、最初の返事が速くなる(声と音声認識はすでに先読みしている)。

先読みは返事を止めない。失敗しても・遅くても、起動画面は上限の時間で開き、会話はふつうに使える
(読み込みは最初の返事のときにあらためて起きるだけ)。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from sentinel_core.db.store import Store

log = logging.getLogger("sentinel.startup")

# 段階の状態。waiting=まだ / running=進行中 / ok=済み / skipped=飛ばした / failed=失敗した。
# skipped と failed も「起動画面はもう待たなくてよい」の意味(開くのを止めない)
StageState = Literal["waiting", "running", "ok", "skipped", "failed"]
FINISHED: frozenset[str] = frozenset({"ok", "skipped", "failed"})

# 歯車 →「エヴァの行動」→「起動時にエヴァを先に起こす」の保存先(kv)。無ければ config の値
WARMUP_KEY = "startup.warmup"


@dataclass
class Stage:
    id: str  # core / memory / eva(画面はこの名前で段階を見分ける)
    state: StageState = "waiting"
    detail: str = ""  # 起動画面の下の行に出す短い説明(「モデルを GPU に読み込み中」など)

    def to_json(self) -> dict[str, str]:
        return {"id": self.id, "state": self.state, "detail": self.detail}


@dataclass(frozen=True)
class StartupConfig:
    """config の startup 節。意味は MAINTENANCE.md「起動画面」。"""

    warmup: bool = True  # 先読みするか(歯車で変えたらそちらが優先)
    offer_skip_after_sec: float = 20.0  # 起動画面が「先に開く」ボタンを出すまでの秒数
    open_after_sec: float = 40.0  # 起動画面が待つのをやめて開くまでの秒数
    min_show_sec: float = 1.2  # 早く終わっても起動画面を見せる最短の秒数(チラつき防止)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> StartupConfig:
        return cls(
            warmup=bool(d.get("warmup", True)),
            offer_skip_after_sec=float(d.get("offer_skip_after_sec", 20)),
            open_after_sec=float(d.get("open_after_sec", 40)),
            min_show_sec=float(d.get("min_show_sec", 1.2)),
        )


# 先読みの結果。LLM 側は ok / unreachable / failed / unsupported、声は ok / off / failed
LlmWarm = Callable[[], Awaitable[str]]
VoiceWarm = Callable[[], Awaitable[str]]


class StartupService:
    """起動の3段階を持ち、lifespan から先読みを始める係。"""

    def __init__(
        self,
        store: Store,
        config: StartupConfig,
        warm_llm: LlmWarm,
        warm_voice: VoiceWarm,
    ) -> None:
        self._store = store
        self._config = config
        self._warm_llm = warm_llm
        self._warm_voice = warm_voice
        self._started_at = time.monotonic()
        # コアの段階は、この窓口が答えられる時点で済んでいる
        self._stages = {
            "core": Stage("core", "ok"),
            "memory": Stage("memory"),
            "eva": Stage("eva"),
        }
        self._task: asyncio.Task[None] | None = None
        # 先読みにかかった秒数(ログと画面の確認用)。終わるまでは None
        self.warmup_seconds: float | None = None

    # --- 設定(歯車から変える)---

    @property
    def warmup_enabled(self) -> bool:
        saved = self._store.get_state(WARMUP_KEY)
        if saved is None:
            return self._config.warmup
        return saved == "1"

    def set_warmup(self, on: bool) -> None:
        self._store.set_state(WARMUP_KEY, "1" if on else "0")

    # --- lifespan から呼ぶ ---

    def memory_ready(self) -> None:
        """データベースと記憶の係の準備ができた(lifespan で記憶の係を始めた直後に呼ぶ)。"""
        self._set("memory", "ok")

    def start(self) -> None:
        """エヴァを起こす段階を裏で始める。待たない(lifespan を止めると起動が遅れるため)。"""
        if not self.warmup_enabled:
            self._set("eva", "skipped", "先読みはオフです")
            return
        self._task = asyncio.get_running_loop().create_task(self._wake_eva())

    async def aclose(self) -> None:
        """コアを閉じるとき。先読みの途中なら取りやめる(閉じるのを待たせない)。"""
        if self._task and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    # --- 窓口(GET /v1/system/startup)---

    def status(self) -> dict[str, Any]:
        stages = [s.to_json() for s in self._stages.values()]
        return {
            "stages": stages,
            # すべての段階が済んだ(飛ばした・失敗したも含む)。起動画面はこれで閉じてよい
            "done": all(s.state in FINISHED for s in self._stages.values()),
            "warmup": self.warmup_enabled,
            "elapsed_sec": round(time.monotonic() - self._started_at, 2),
            # 起動画面の待ち方(秒)。値は config にだけ置き、画面は毎回ここから読む
            "timing": {
                "offer_skip_after_sec": self._config.offer_skip_after_sec,
                "open_after_sec": self._config.open_after_sec,
                "min_show_sec": self._config.min_show_sec,
            },
        }

    def settings_json(self) -> dict[str, bool]:
        return {"warmup": self.warmup_enabled}

    # --- 中身 ---

    def _set(self, stage: str, state: StageState, detail: str = "") -> None:
        s = self._stages[stage]
        s.state, s.detail = state, detail

    async def _wake_eva(self) -> None:
        """LLM と声を同時に先読みする。声は CPU、LLM は GPU なので取り合わない。"""
        began = time.monotonic()
        self._set("eva", "running", "モデルを GPU に読み込み中")
        voice_task = asyncio.create_task(self._safe(self._warm_voice, "声"))
        try:
            llm = await self._safe(self._warm_llm, "LLM")
            if llm == "ok" and not voice_task.done():
                # LLM が先に済んだら、残りの声を待つ間だけ説明を変える
                self._set("eva", "running", "声を準備中")
            voice = await voice_task
        finally:
            # 閉じるときに取りやめられたら、声の先読みも一緒に止める(置き去りにしない)
            voice_task.cancel()
        self.warmup_seconds = round(time.monotonic() - began, 2)
        log.info("エヴァの先読み: LLM=%s 声=%s %.1f秒", llm, voice, self.warmup_seconds)

        # 段階の結果は LLM で決める(声が使えなくても会話はできるので、失敗にはしない)
        if llm == "ok":
            self._set("eva", "ok", "")
        elif llm == "unreachable":
            self._set("eva", "skipped", "エヴァの頭脳(Ollama)が見つかりません")
        elif llm == "unsupported":
            self._set("eva", "skipped", "")  # 先読みできない LLM(テストの偽物など)
        else:
            self._set("eva", "failed", "モデルを読み込めませんでした")

    async def _safe(self, fn: Callable[[], Awaitable[str]], label: str) -> str:
        """先読みの1つを呼ぶ。思わぬ失敗でも起動を止めず、"failed" として扱う。"""
        try:
            return await fn()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning("%sの先読みに失敗しました", label, exc_info=True)
            return "failed"
