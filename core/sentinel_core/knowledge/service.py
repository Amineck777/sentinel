"""知識の係: フォルダを読み直し、埋め込みを作り、発言に合う資料を探す。

読み直すのは、起動して少したってから・夜の振り返り・歯車のボタン・フォルダを変えたとき。
変わったファイルだけを読み、埋め込み(CPU)は返事を作っている間は休む。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sentinel_core.db import Store
from sentinel_core.db.store import now_iso
from sentinel_core.knowledge import lookup, reader
from sentinel_core.knowledge.lookup import Lookup
from sentinel_core.knowledge.settings import KnowledgeSettings
from sentinel_core.knowledge.store import Hit, KnowledgeStore
from sentinel_core.memory.embedder import Embedder, EmbedError

log = logging.getLogger("sentinel.knowledge")

_BATCH = 8  # 埋め込みを1回に作る塊の数。小さめにして、話しかけられたらすぐ休めるようにする
_EMBED_TIMEOUT = 120.0  # 裏の仕事なので長く待つ(最初はモデルの読み込みから始まる)
_CANDIDATES = 12  # 意味・言葉それぞれの検索で見る塊の数


@dataclass(frozen=True)
class KnowledgeConfig:
    """調整値(config.yaml の knowledge:。意味は MAINTENANCE「手元の資料(知識)」)。"""

    chunk_tokens: int
    context_tokens: int
    max_distance: float
    asked_max_distance: float
    max_files: int
    max_total_mb: float
    startup_delay_sec: float
    night_minutes: float

    @classmethod
    def from_dict(cls, cfg: Mapping[str, Any]) -> KnowledgeConfig:
        return cls(
            chunk_tokens=max(50, int(cfg["chunk_tokens"])),
            context_tokens=int(cfg["context_tokens"]),
            max_distance=float(cfg["max_distance"]),
            asked_max_distance=float(cfg["asked_max_distance"]),
            max_files=int(cfg["max_files"]),
            max_total_mb=float(cfg["max_total_mb"]),
            startup_delay_sec=float(cfg["startup_delay_sec"]),
            night_minutes=float(cfg["night_minutes"]),
        )


class KnowledgeService:
    def __init__(
        self,
        store: Store,
        embedder: Embedder | None,
        cfg: KnowledgeConfig,
        *,
        skip: Callable[[], Path] | None = None,
        is_busy: Callable[[], bool] = lambda: False,
    ) -> None:
        """skip: 読まないフォルダ(今の記憶の書き出し先)。is_busy: 返事を作っている最中か。"""
        self.settings = KnowledgeSettings(store)
        self.store = KnowledgeStore(store.path)
        self._embedder = embedder  # None なら言葉だけで探す
        self._cfg = cfg
        self._skip = skip
        self._is_busy = is_busy
        self._lock = asyncio.Lock()  # 読み直しは1つずつ
        self._task: asyncio.Task[None] | None = None
        self._again = False  # 読み直しの途中でまた頼まれた(フォルダを変えた)
        self._stop = threading.Event()  # 終了時に、別スレッドの読み込みを止める合図

    # --- 起動と終了 ---

    def start(self) -> None:
        """起動して少したってから、変わったファイルを読み直す。"""
        if self.settings.roots():
            self._spawn(self._cfg.startup_delay_sec)

    async def aclose(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    @property
    def running(self) -> bool:
        return self._lock.locked()

    def refresh_soon(self) -> None:
        """裏で読み直す(歯車のボタン・フォルダを変えたとき)。待たない。"""
        idle = self._task is None or self._task.done()
        if self.running:
            # 今の回は前の一覧で動いているので、終わったらもう1回。
            # 夜の振り返りが動かしている回なら、その後ろに並ぶ
            self._again = True
            if idle:
                self._spawn(0)
            return
        if self._task is not None:
            self._task.cancel()  # 起動直後の待ち時間なら、待たずに始める
        self._spawn(0)

    def _spawn(self, delay: float) -> None:
        async def job() -> None:
            if delay:
                await asyncio.sleep(delay)
            while True:
                try:
                    await self.refresh()
                except Exception:
                    log.exception("手元の資料を読み直せませんでした")
                if not self._again:
                    return

        self._task = asyncio.create_task(job())

    # --- 読み直し ---

    async def refresh(self, *, until: float | None = None) -> dict[str, Any]:
        """変わったファイルを読み、足りない埋め込みを作る。結果は歯車に出すため保存する。

        until(time.monotonic の値)を過ぎたら埋め込みを途中でやめる。続きは次の読み直しで作る。
        """
        async with self._lock:
            self._again = False
            # 数千ファイルを読むことがあるので、会話を止めないよう別スレッドで行う
            result = await asyncio.to_thread(self._scan, self.settings.roots())
            self.settings.save_last(result)
            result["embed_error"] = await self._embed(until)
            self.settings.save_last(result)
            return result

    async def run_nightly(self) -> dict[str, Any] | None:
        """夜の振り返りから呼ぶ。フォルダを選んでいなければ何もしない(None)。"""
        if not self.settings.roots():
            return None
        return await self.refresh(until=time.monotonic() + self._cfg.night_minutes * 60)

    def _scan(self, roots: list[Path]) -> dict[str, Any]:
        """フォルダを見て、表をそろえる。別スレッドで動く。"""
        rule = f"{reader.RULE_VERSION}:{self._cfg.chunk_tokens}"
        same_rule = self.settings.rule() == rule
        skip = [self._skip()] if self._skip is not None else []
        out: dict[str, Any] = {"at": now_iso(), "read": 0, "removed": 0, "failed": 0}
        missing: list[str] = []
        limited = False
        count, total = 0, 0
        gone = self.store.docs_outside(roots)
        for root in roots:
            if not root.is_dir():
                # 外付けドライブが外れているだけかもしれないので、前に読んだ分は消さない
                missing.append(str(root))
                continue
            known = self.store.known(root)
            for found in reader.find_files(root, skip):
                if self._stop.is_set():
                    return {**out, "stopped": True}
                if (
                    count >= self._cfg.max_files
                    or total + found.size > self._cfg.max_total_mb * 1024 * 1024
                ):
                    limited = True
                    break
                count += 1
                total += found.size
                path = found.path.relative_to(root).as_posix()
                old = known.pop(path, None)
                if (
                    old is not None
                    and same_rule
                    and (old["size"], old["mtime"]) == (found.size, found.mtime)
                ):
                    continue
                self._read(root, path, found, old if same_rule else None, out)
            gone += [d["id"] for d in known.values()]
        self.store.drop_docs(gone)
        self.settings.save_rule(rule)
        return {**out, "removed": len(gone), "missing": missing, "limited": limited}

    def _read(
        self,
        root: Path,
        path: str,
        found: reader.Found,
        old: dict[str, Any] | None,
        out: dict[str, Any],
    ) -> None:
        """ファイル1つを読んで入れる。読めないファイルは理由を残して、ほかを続ける。"""
        try:
            data = found.path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if old is not None and old["hash"] == digest:
                self.store.touch(old["id"], found)
                return
            chunks = reader.split(
                reader.decode(data),
                title=found.path.stem,
                markdown=found.path.suffix.lower() == ".md",
                max_tokens=self._cfg.chunk_tokens,
            )
        except (OSError, reader.UnreadableError) as e:
            reason = str(e) if isinstance(e, reader.UnreadableError) else "ファイルを開けません"
            # 指紋を空にしておくと、次に読めるようになったとき必ず読み直す
            self.store.save_doc(root, path, found, "", [], error=reason)
            out["failed"] += 1
            return
        self.store.save_doc(root, path, found, digest, chunks)
        out["read"] += 1

    async def _embed(self, until: float | None) -> str | None:
        """足りない埋め込みを作る。作れなければ理由を返す(言葉での検索はそのまま使える)。"""
        if self._embedder is None:
            return None
        while until is None or time.monotonic() < until:
            if self._again:
                return None  # フォルダが変わった。外したフォルダの分まで作らないよう、先に読み直す
            if self._is_busy():
                await asyncio.sleep(1)  # CPU を返事に譲る
                continue
            model = self._embedder.model
            todo = await asyncio.to_thread(self.store.without_embedding, model, _BATCH)
            if not todo:
                return None
            try:
                vectors = await self._embedder.embed([t for _, t in todo], timeout=_EMBED_TIMEOUT)
            except EmbedError as e:
                log.warning("資料の埋め込みを作れませんでした(言葉だけで探します): %s", e)
                return str(e)
            await asyncio.to_thread(
                self.store.save_embeddings, model, [i for i, _ in todo], vectors
            )
        return None

    # --- 探す ---

    async def look(self, text: str, previous: str = "") -> Lookup:
        """マスターの発言に合う資料を探す。previous は1つ前のマスターの発言。"""
        mode = self.settings.mode()
        look = Lookup(asked=lookup.is_asked(text), to_do=lookup.is_to_do(text))
        if mode == "off" or (mode == "on_request" and not look.asked):
            return Lookup()
        if self.store.counts()["chunks"] == 0:
            return Lookup()
        words = lookup.topic_words(text)
        if not words and look.asked:
            # 「メモを見て」だけなら、何の話かは前の発言にある
            text, words = f"{previous}\n{text}", lookup.topic_words(previous)
        if not look.asked and not lookup.has_topic(text):
            return look  # 「うん」「そうだね」のような、話題の無い一言
        vec: list[float] | None = None
        if self._embedder is not None:
            with contextlib.suppress(EmbedError):  # 作れなければ言葉だけで探す
                vec = (await self._embedder.embed([text], query=True))[0]
        found = await asyncio.to_thread(self._candidates, words, vec)
        look.hits = lookup.fit(
            lookup.choose(
                found,
                words,
                asked=look.asked,
                max_distance=self._cfg.max_distance,
                asked_max_distance=self._cfg.asked_max_distance,
            ),
            self._cfg.context_tokens,
        )
        return look

    def _candidates(self, words: list[str], vec: list[float] | None) -> list[Hit]:
        model = self._embedder.model if self._embedder is not None else None
        near = self.store.near(vec, model, _CANDIDATES) if vec is not None and model else []
        return [*near, *self.store.with_words(words, _CANDIDATES, vec, model)]

    # --- 画面 ---

    def status(self) -> dict[str, Any]:
        return {
            "roots": [str(p) for p in self.settings.roots()],
            "mode": self.settings.mode(),
            "running": self.running,
            "last": self.settings.last(),
            "limits": {"files": self._cfg.max_files, "mb": self._cfg.max_total_mb},
            **self.store.counts(),
        }
