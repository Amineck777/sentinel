"""気分の知らせ係(ADR 0118 §2・§5、学習ノート 19)。

1分ごとに今のキャラの気分(脳波モード・待機中の顔・声のささやき)を計算し、
WS の `mood` イベントで画面へ送る。画面(チャット窓)はそれをアバター窓へ渡す。

もう一つの役目は「眠っている間に記憶を整理する」こと。一番強い帯が δ(眠り)か θ(まどろみ)に
なったら、記憶の整理係(memory/organizer.py)を動かす。
整理係は今まで「無操作60分」で動いていたが、その条件を「エヴァが休んでいるとき」に言い換えたもの
(時間の条件は残すので、疑似感情がオフでも整理は動く)。整理係の側で「前回から間が空いたか」
「会話中でないか」を確かめるので、何度呼んでも重くはならない。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import Any, Protocol

from sentinel_core.emotion.engine import AffectEngine
from sentinel_core.events import EventHub

log = logging.getLogger("sentinel.emotion")

# 休んでいる帯(記憶の整理を動かす)
RESTING = ("delta", "theta")
# 整理を動かすのは、最後に話してからこの分数以上たってから(起動直後や、話の合間には動かさない)
REST_MIN_IDLE = 10


class _Organizer(Protocol):
    @property
    def running(self) -> bool: ...

    async def run(self, trigger: str = "manual") -> dict[str, Any]: ...


class MoodTicker:
    def __init__(
        self,
        engine: AffectEngine,
        hub: EventHub,
        active_id: Callable[[], str | None],
        *,
        organizer: _Organizer | None = None,
        interval_seconds: float = 60,
    ) -> None:
        self._engine = engine
        self._hub = hub
        self._active_id = active_id
        self._organizer = organizer
        self._interval = interval_seconds
        self._task: asyncio.Task[None] | None = None
        self._rest_job: asyncio.Task[Any] | None = None

    def start(self) -> None:
        if self._task is None and self._interval > 0:
            self._task = asyncio.get_running_loop().create_task(self._loop())

    async def aclose(self) -> None:
        for t in (self._task, self._rest_job):
            if t and not t.done():
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await t
        self._task = None

    async def publish(self) -> dict[str, Any] | None:
        """今の気分を1回送る(ターンの始まり・終わりにも呼ぶ)。キャラなしなら何もしない。"""
        mood = self._engine.mood(self._active_id())
        if mood is None:
            return None
        await self._hub.publish({"type": "mood", **mood})
        return mood

    def kick(self) -> None:
        """今すぐ送る(待たない)。会話の流れから呼ぶ。"""
        with contextlib.suppress(RuntimeError):
            asyncio.get_running_loop().create_task(self.publish())

    async def _loop(self) -> None:
        while True:
            try:
                mood = await self.publish()
                idle = mood["idle_minutes"] if mood else None
                if (
                    mood
                    and mood["waves"]["dominant"] in RESTING
                    and idle is not None
                    and idle >= REST_MIN_IDLE
                ):
                    self._rest()
            except Exception:  # 知らせの失敗でコアを落とさない
                log.exception("気分の知らせで予期しないエラー")
            await asyncio.sleep(self._interval)

    def _rest(self) -> None:
        """休んでいる間に、記憶の整理を1回動かす(動いていなければ)。"""
        if self._organizer is None or self._organizer.running:
            return
        if self._rest_job and not self._rest_job.done():
            return
        self._rest_job = asyncio.get_running_loop().create_task(self._organizer.run("rest"))
