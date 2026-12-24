"""記憶づくりをいつ動かすか(ADR 0116 論点2: 会話の区切り)。

GPU(8GB)はチャットの生成と記憶づくりを同時にこなせない。そこで:
- マスターが話しかけたら、動いている記憶づくりを止める(会話を優先。途中の結果は捨てる)
- 返答が終わってから idle_seconds(既定15分)何も無ければ、まだ記憶にしていない発言をまとめて処理する
- 起動の少しあと(startup_delay_seconds)にも処理する。前回、強制終了などで作れなかった分のため
- アプリ終了時にも、時間を区切って処理を試みる

途中で止めても半端な記憶は残らない。結果は最後に1トランザクションで書くため(longterm/saving.py)。

記憶を作ったあと、意味の検索用の埋め込みも作る(PR3)。埋め込みは CPU で作るので GPU は使わない。
埋め込みを作るときに、意味がほぼ同じ事実(言い換えの重複)を1つにまとめる。

最後に、新しい記憶と意味の近い記憶の関係を LLM に推測させる(記憶のグラフ 段階3、inferrer.py)。
これも GPU を使うので、記憶づくりと同じく、話しかけられたら止まる。
夜の振り返りを使っているときは、推測を昼は行わず、夜にまとめて行う(infer_backlog)。
記憶づくりそのものは、その日のうちに思い出せるように、今までどおり会話の区切りで行う。

記憶の整理係(段階5、organizer.py)をつなぐと、話しかけた・返答が終わった・起動・終了の合図を
整理係にも渡す。整理係は記憶づくりと同じ鍵(lock)を使い、GPU を使う仕事を同時に1つにする。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Coroutine, Sequence
from typing import Any, TypeVar

from sentinel_core.character.registry import CharacterRegistry
from sentinel_core.db import now_iso
from sentinel_core.emotion.engine import AffectEngine
from sentinel_core.llm.client import LLMClient, LLMUnavailableError
from sentinel_core.memory import graph
from sentinel_core.memory.embedder import Embedder, EmbedError
from sentinel_core.memory.extractor import ExtractionError, extract
from sentinel_core.memory.inferrer import InferenceError, Pair, infer
from sentinel_core.memory.longterm import LongTermStore, PendingMessage
from sentinel_core.memory.organizer import Organizer
from sentinel_core.token_budget import estimate_message_tokens

log = logging.getLogger("sentinel.memory")

T = TypeVar("T")


def _zero() -> dict[str, int]:
    """記憶づくり1回分の件数(すべて 0)。

    entities は新しく覚えた人物・概念などの数、embedded は埋め込みを作った数、
    merged は意味が同じとしてまとめた事実の数、inferred は推測して張った関係の線の数。
    """
    return {
        "episodes": 0,
        "facts": 0,
        "corrections": 0,
        "entities": 0,
        "failed": 0,
        "embedded": 0,
        "merged": 0,
        "inferred": 0,
    }


# 関係の推測で、1回の LLM 呼び出しに見せる組の数の上限(多すぎると小さなモデルが取りこぼす)
PAIRS_PER_CALL = 15

# 同じ範囲で何回失敗したら諦めて先へ進むか(壊れた出力が続くと、毎回やり直して GPU を使い続けるため)
MAX_FAILURES = 3


class MemoryScheduler:
    def __init__(
        self,
        longterm: LongTermStore,
        llm: LLMClient,
        characters: CharacterRegistry,
        default_model: str,
        *,
        idle_seconds: float = 900,
        startup_delay_seconds: float = 30,
        chunk_tokens: int = 2500,
        is_busy: Callable[[], bool] = lambda: False,
        chat_model: Callable[[], str | None] = lambda: None,
        embedder: Embedder | None = None,
        dedup_max_distance: float = 0.08,
        embed_timeout_sec: float = 30,
        similar_max_distance: float = 0.4,
        similar_max_links: int = 3,
        infer_max_distance: float = 0.55,
        infer_candidates: int = 10,
        infer_nodes_per_run: int = 12,
    ) -> None:
        self._lt = longterm
        self._llm = llm
        self._characters = characters
        self._default_model = default_model  # 記録用(Pack がモデルを指定しないときの名前)
        self._idle_seconds = idle_seconds
        self._startup_delay = startup_delay_seconds
        # 1回の記憶づくりで LLM に読ませる会話の量。長い会話は、この大きさで区切って何回かに分ける
        self._chunk_tokens = chunk_tokens
        # チャットが生成中かどうか(ChatService が教える)。生成中は記憶づくりを始めない
        self._is_busy = is_busy
        # 記憶づくりに使うモデル名(ChatService.active_model)。今チャットで使っているモデルを使う。
        # - そのモデルは確実に入っていて、GPU にも載っている(読み込み直しが起きない)
        # - 昔のセッションのキャラのモデル(汎用モードの llm.chat_model など)は、
        #   もう入っていないことがある(入っていないと 404 で全部止まる)
        # None なら設定の llm.chat_model
        self._chat_model = chat_model
        # 意味の検索用の埋め込みを作るもの。None なら作らない(キーワード検索だけになる)
        self._embedder = embedder
        # 新しい事実と、すでにある事実の距離がこれ以下なら「同じ事実の言い換え」とみなしてまとめる。
        # 大きくすると別の事実までまとめてしまう(「猫を飼っている」と「犬を飼っている」など)。
        # 別の事実を消すより重複が残る方がまし(重複は記憶の画面で消せる)なので、小さめにしてある
        self._dedup_max_distance = dedup_max_distance
        # 埋め込みを作る1回の上限(秒)。最初の1回はモデルを読み込むので長めに待つ
        self._embed_timeout = embed_timeout_sec
        # 記憶のグラフで「意味が近い」(similar_to)線を張る距離の上限と、1つの記憶から張る数。
        # まとめる(dedup)ほど近くはないが、話題が同じ記憶どうしをつなぐ。0 なら張らない
        self._similar_max_distance = similar_max_distance
        self._similar_max_links = similar_max_links
        # 関係の推測(段階3)。新しい記憶1つにつき、距離 infer_max_distance 以下の近い記憶を
        # infer_candidates 件まで LLM に見せる。1回の区切りで扱う記憶は infer_nodes_per_run 件まで
        # (前の版から残っている記憶は、区切りのたびに少しずつ進める。GPU を長く占めないため)
        self._infer_max_distance = infer_max_distance
        self._infer_candidates = infer_candidates
        self._infer_nodes_per_run = infer_nodes_per_run
        self._timer: asyncio.Task[None] | None = None  # 区切りを待つタイマー
        self._job: asyncio.Task[Any] | None = None  # 動いている記憶づくり
        self._lock = asyncio.Lock()  # 記憶づくりは同時に1つだけ
        # 埋め込みづくりも同時に1つだけ(記憶づくりの後と、記憶の窓で直した後の両方から呼ばれる)
        self._index_lock = asyncio.Lock()
        self._index_task: asyncio.Task[tuple[int, int]] | None = None
        self._affect: AffectEngine | None = None  # 疑似感情の係。attach_affect でつなぐ
        self._organizer: Organizer | None = None  # 記憶の整理係(段階5)。attach_organizer でつなぐ
        # 話しかけられたことを一緒に知らせる先(夜の振り返り。ADR 0129)
        self._activity_listeners: list[Callable[[], None]] = []
        # 重い仕事(関係の推測)を夜の振り返りに任せるか。attach_night でつなぐ
        self._night_only: Callable[[], bool] = lambda: False

    @property
    def lock(self) -> asyncio.Lock:
        """GPU を使う記憶の仕事の鍵。整理係にも渡し、記憶づくりと同時に動かないようにする。"""
        return self._lock

    def attach_affect(self, engine: AffectEngine) -> None:
        """疑似感情の係をつなぐ。記憶づくりのついでに、気持ちと関係の変化も判定する(ADR 0118)。"""
        self._affect = engine

    def attach_organizer(self, organizer: Organizer) -> None:
        self._organizer = organizer

    def attach_night(self, night_only: Callable[[], bool]) -> None:
        """重い仕事を夜に任せるかを、その都度聞く先をつなぐ(歯車の切り替えがすぐ効くように)。"""
        self._night_only = night_only

    def add_activity_listener(self, fn: Callable[[], None]) -> None:
        """話しかけられたとき一緒に呼ぶ関数を足す(夜の振り返りを止めるため。ADR 0129)。"""
        self._activity_listeners.append(fn)

    # --- 合図(ChatService / app.py から呼ぶ) ---
    def start(self) -> None:
        """起動時に呼ぶ。少し待ってから、前回の積み残しを処理する。"""
        if self._startup_delay >= 0:
            self._restart_timer(self._startup_delay)
        if self._organizer:
            self._organizer.start()

    def on_user_activity(self) -> None:
        """マスターが話しかけた/キャラが話し始める。記憶づくりを止め、タイマーも止める。"""
        self._cancel_timer()
        if self._job and not self._job.done():
            self._job.cancel()  # GPU を会話に譲る。結果は書かれずに捨てられる
        if self._organizer:
            self._organizer.on_user_activity()
        for fn in self._activity_listeners:
            fn()

    def on_turn_finished(self) -> None:
        """返答が終わった。ここから idle_seconds 何も無ければ記憶を作る。"""
        self._restart_timer(self._idle_seconds)
        if self._organizer:
            self._organizer.on_turn_finished()

    async def aclose(self, flush_timeout: float = 0) -> None:
        """終了時に呼ぶ。flush_timeout 秒まで、残りの記憶づくりを試みる。"""
        self._cancel_timer()
        if self._organizer:
            await self._organizer.aclose()  # 整理は終了時には待たない(次の機会にまた動く)
        if flush_timeout > 0:
            with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(self.run_pending(), timeout=flush_timeout)
        if self._job and not self._job.done():
            self._job.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._job
        if self._index_task and not self._index_task.done():
            self._index_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._index_task

    # --- 本体 ---
    async def run_pending(self) -> dict[str, int]:
        """記憶にしていない発言を、すべてのセッションについて処理する。件数の合計を返す。

        チャットの生成中なら何もしない(返答が終われば on_turn_finished でまた予約される)。
        """
        return await self._exclusive(self._run_all) or _zero()

    async def infer_backlog(self, seconds: float) -> int | None:
        """たまっている関係の推測を、seconds 秒までまとめて行う(夜の振り返りから呼ぶ)。

        張った線の数を返す。チャットで止まった・始められなかったら None。
        残りは次の夜に続ける(済んだ記憶には印が付いている)。
        """
        return await self._exclusive(lambda: self._infer_until(time.monotonic() + seconds))

    async def _infer_until(self, deadline: float) -> int:
        added = 0
        while (
            self._embedder is not None
            and self._infer_nodes_per_run > 0
            and time.monotonic() < deadline
            and not self._is_busy()
            and self._lt.nodes_to_infer(self._embedder.model, 1)
        ):
            added += await self.infer_relations()
        return added

    async def _exclusive(self, work: Callable[[], Coroutine[Any, Any, T]]) -> T | None:
        """GPU を使う仕事を1つだけ動かす。チャットの生成中・話しかけられて止めたときは None。"""
        if self._is_busy():
            return None
        async with self._lock:
            job = asyncio.get_running_loop().create_task(work())
            self._job = job
            try:
                return await job
            except asyncio.CancelledError:
                # on_user_activity で止めた。呼び出し元(タイマーや API)には None と返す
                current = asyncio.current_task()
                if current is not None and current.cancelling():
                    raise  # 呼び出し元自身が止められたときは、そのまま伝える
                return None
            finally:
                self._job = None

    async def _run_all(self) -> dict[str, int]:
        total = _zero()
        for session_id, character_id in self._lt.sessions_with_pending():
            try:
                counts = await self._run_session(session_id, character_id)
            except LLMUnavailableError as e:
                # 推論サーバーが止まっている。ほかのセッションも無理なので、今回は終わり
                log.warning("記憶づくりを中断しました(推論サーバーに接続できません): %s", e)
                total["failed"] += 1
                break
            for k, v in counts.items():
                total[k] += v
        # 記憶にし終えたら(何も無くても。前の版で作った記憶にも)、埋め込みを作る
        total["embedded"], total["merged"] = await self.index_embeddings()
        if self._night_only():
            return total  # 関係の推測は、夜の振り返りがまとめて行う
        # 埋め込みができた記憶について、近い記憶との関係を推測する(GPU を使う)
        try:
            total["inferred"] = await self.infer_relations()
        except LLMUnavailableError as e:
            log.warning("関係の推測を中断しました(推論サーバーに接続できません): %s", e)
        return total

    async def infer_relations(self) -> int:
        """まだ推測していない記憶について、意味の近い記憶との関係を LLM に推測させる。

        聞いた組の結果は、LLM の1回の呼び出しごとに保存する(途中で止められても、
        済んだ分は残る)。張った線の数を返す。
        """
        if self._embedder is None or self._infer_nodes_per_run <= 0:
            return 0
        model_embed = self._embedder.model
        chat_model = self._chat_model()
        model_name = chat_model or self._default_model
        nodes = self._lt.nodes_to_infer(model_embed, self._infer_nodes_per_run)
        if not nodes:
            return 0
        batch = graph.Batch("inferrer", f"関係を推測した({model_name})")
        added = 0
        pairs: list[Pair] = []
        waiting: list[str] = []  # 組を集めたが、まだ LLM に聞いていない記憶
        for node_id, kind, text, vec in nodes:
            for cid, ckind, ctext, d in self._lt.infer_candidates(
                node_id,
                vec,
                model_embed,
                also=waiting,
                limit=self._infer_candidates,
                max_distance=self._infer_max_distance,
            ):
                pairs.append(Pair(node_id, kind, text, cid, ckind, ctext, d))
            waiting.append(node_id)
            if len(pairs) >= PAIRS_PER_CALL:
                if self._is_busy():  # チャットが始まったら譲る(印は付けないので、次の機会に聞く)
                    return added
                added += await self._ask(batch, pairs, waiting, chat_model, model_embed)
                pairs, waiting = [], []
        if not self._is_busy():
            added += await self._ask(batch, pairs, waiting, chat_model, model_embed)
        if added:
            log.info("記憶どうしの関係を %d 本推測しました", added)
        return added

    async def _ask(
        self,
        batch: graph.Batch,
        pairs: list[Pair],
        done: list[str],
        chat_model: str | None,
        model_embed: str,
    ) -> int:
        """組を LLM に聞いて保存する。読み取れない答えなら、その組は聞いたことにして先へ進む
        (壊れた答えが続くと、毎回同じ組で GPU を使い続けるため)。"""
        if not done:
            return 0
        relations = []
        if pairs:
            try:
                relations = await infer(self._llm, pairs, chat_model)
            except InferenceError as e:
                log.warning("関係の推測の答えを読めませんでした: %s", e)
        return self._lt.save_inferred(batch, relations, done, model_embed)

    def schedule_index(self) -> None:
        """埋め込みづくりを裏で始める(記憶の窓で直した・戻した記憶を、すぐ意味の検索で引けるように)。

        埋め込みは CPU で作るので、会話(GPU)とは取り合わない。
        """
        if self._embedder is None:
            return
        if self._index_task is None or self._index_task.done():
            self._index_task = asyncio.get_running_loop().create_task(self.index_embeddings())

    async def index_embeddings(self) -> tuple[int, int]:
        """埋め込みがまだ無い記憶に埋め込みを作る。(作った数, まとめた重複の数) を返す。

        失敗しても(埋め込みモデルが無いなど)記憶づくりは失敗にしない。次の機会にまた試す。
        """
        if self._embedder is None:
            return 0, 0
        async with self._index_lock:
            return await self._index_embeddings(self._embedder)

    async def _index_embeddings(self, embedder: Embedder) -> tuple[int, int]:
        model = embedder.model
        made = merged = 0
        while True:
            items = self._lt.missing_embeddings(model, limit=16)
            if not items:
                break
            try:
                vectors = await embedder.embed(
                    [text for _, _, text in items], timeout=self._embed_timeout
                )
            except EmbedError as e:
                log.warning("埋め込みを作れませんでした(キーワード検索だけで続けます): %s", e)
                break
            # 重複探しと保存は、記憶が増えるほど重くなる(1件ごとに全部の記憶と距離を測る)。
            # イベントループの上で動かすと返事や声が止まるので、別のスレッドで動かす(健康診断 H1)。
            # DB の接続は呼び出しごとに開くので、スレッドをまたいでも安全
            m, g = await asyncio.to_thread(self._store_vectors, model, items, vectors)
            made += m
            merged += g
        # 「意味が近い」線を張るのも、全部の記憶との距離を測るので別のスレッドで
        await asyncio.to_thread(self._link_similar, model)
        return made, merged

    def _store_vectors(
        self,
        model: str,
        items: Sequence[tuple[str, str, str]],
        vectors: Sequence[list[float]],
    ) -> tuple[int, int]:
        """埋め込みを保存する。言い換えの重複は先にあった事実へまとめる。(保存した数, まとめた数)

        別のスレッドから呼ぶ(_index_embeddings)。イベントループの物(asyncio の鍵など)には触らない。
        """
        made = merged = 0
        for (item_type, item_id, _), vec in zip(items, vectors, strict=True):
            # マスターが画面で直した・確かめた事実は、自動でまとめない(直した意味が消えるため)
            if (
                item_type == "fact"
                and self._dedup_max_distance > 0
                and not self._lt.is_confirmed(item_id)
            ):
                # 古い順に処理するので、すでに埋め込みのある事実 = 先にあった事実と比べる
                near = self._lt.search_vector(
                    vec,
                    model,
                    None,
                    limit=1,
                    max_distance=self._dedup_max_distance,
                    episodes=False,
                )
                if near and near[0].item_id != item_id:
                    self._lt.merge_duplicate(item_id, near[0].item_id, near[0].score)
                    log.info("同じ意味の事実をまとめました: %s → %s", item_id, near[0].item_id)
                    merged += 1
                    continue  # まとめた方は思い出さないので、埋め込みも要らない
            self._lt.save_embedding(item_type, item_id, model, vec)
            made += 1
        return made, merged

    def _link_similar(self, model: str) -> int:
        """埋め込みのある記憶を、意味の近い記憶と線でつなぐ(記憶のグラフ 段階2)。

        記憶ごとに一度だけ探す(探し終えた印を付ける)。前の版で作った記憶にも、ここで張る。
        埋め込みは作ってあるので、モデルは呼ばない(距離を測るだけ)。張った線の数を返す。
        """
        if self._similar_max_distance <= 0 or self._similar_max_links <= 0:
            return 0
        batch = graph.Batch("system", "意味の近い記憶をつないだ")
        added = 0
        while True:
            items = self._lt.unlinked_embeddings(model)
            if not items:
                break
            for _, item_id, vec in items:
                added += self._lt.link_similar(
                    batch,
                    item_id,
                    vec,
                    model,
                    max_distance=self._similar_max_distance,
                    max_links=self._similar_max_links,
                )
        if added:
            log.info("意味の近い記憶を %d 本の線でつなぎました", added)
        return added

    async def _run_session(self, session_id: str, character_id: str | None) -> dict[str, int]:
        total = {"episodes": 0, "facts": 0, "corrections": 0, "entities": 0, "failed": 0}
        pack = self._characters.get(character_id)
        model = self._chat_model()  # 今チャットで使っているモデル(上の説明を参照)
        model_name = model or self._default_model
        name = pack.display_name if pack else "アシスタント"
        for chunk in self._chunks(self._lt.pending_messages(session_id)):
            started_at = now_iso()
            t0 = time.monotonic()

            def record(
                status: str,
                error: str,
                ms: int = 0,
                part: list[PendingMessage] = chunk,  # 今のまとまりを既定値で固定する
                started: str = started_at,
            ) -> None:
                """記憶を作らなかった回(飛ばした・失敗した)を記録する。"""
                self._lt.record_job(
                    session_id=session_id,
                    character_id=character_id,
                    from_rowid=part[0].rowid,
                    to_rowid=part[-1].rowid,
                    status=status,
                    model=model_name,
                    started_at=started,
                    duration_ms=ms,
                    error=error,
                )

            if not any(m.role == "user" for m in chunk):
                # キャラの挨拶だけ、などマスターの発言が無いまとまりは記憶にしない
                record("skipped", "マスターの発言なし")
                continue
            if not any(m.role == "assistant" for m in chunk):
                # 返事が1つも無いまとまり = 推論サーバーの停止などで答えられなかった会話。
                # 「エラーで応答が得られなかった」という出来事は記憶にしない。
                # エラーそのものは観測ログ(turn_logs.error)に残っている
                record("skipped", "返事なし(エラーのみ)")
                continue
            if self._lt.failure_count(session_id, chunk[0].rowid) >= MAX_FAILURES:
                record("skipped", f"{MAX_FAILURES}回失敗したため飛ばした")
                continue
            try:
                result = await extract(
                    self._llm,
                    chunk,
                    self._lt.active_facts(),
                    name,
                    model,
                    known_entities=self._lt.known_entity_names(),
                    # キャラがいて疑似感情があるときだけ、気持ちと関係の判定を相乗りさせる
                    with_affect=self._affect is not None and self._affect.active(character_id),
                )
            except ExtractionError as e:
                record("failed", str(e), int((time.monotonic() - t0) * 1000))
                total["failed"] += 1
                continue
            except LLMUnavailableError as e:
                record("failed", str(e), int((time.monotonic() - t0) * 1000))
                raise
            counts = self._lt.save_extraction(
                session_id=session_id,
                character_id=character_id,
                messages=chunk,
                result=result,
                model=model_name,
                started_at=started_at,
                duration_ms=int((time.monotonic() - t0) * 1000),
            )
            for k, v in counts.items():
                total[k] += v
            if self._affect and result.affect:
                # 区切りの気持ちと関係の変化を、疑似感情の係に渡す(出来事とつなぐ)
                last_user = next((m.id for m in reversed(chunk) if m.role == "user"), None)
                try:
                    self._affect.on_break(character_id, result.affect, result.episode_id, last_user)
                except Exception:  # 気持ちの記録の失敗で、記憶づくりを止めない
                    log.exception("区切りの気持ちを記録できませんでした")
            log.info("記憶を作りました: %s %s", session_id, counts)
        return total

    def _chunks(self, pending: list[PendingMessage]) -> list[list[PendingMessage]]:
        """発言を、chunk_tokens に収まる大きさのまとまりに区切る(古い順)。"""
        chunks: list[list[PendingMessage]] = []
        current: list[PendingMessage] = []
        used = 0
        for m in pending:
            cost = estimate_message_tokens(m.content)
            if current and used + cost > self._chunk_tokens:
                chunks.append(current)
                current, used = [], 0
            current.append(m)
            used += cost
        if current:
            chunks.append(current)
        return chunks

    # --- タイマー ---
    def _restart_timer(self, delay: float) -> None:
        self._cancel_timer()
        self._timer = asyncio.get_running_loop().create_task(self._fire_after(delay))

    def _cancel_timer(self) -> None:
        if self._timer and not self._timer.done():
            self._timer.cancel()
        self._timer = None

    async def _fire_after(self, delay: float) -> None:
        await asyncio.sleep(delay)
        try:
            await self.run_pending()
        except Exception:  # 記憶づくりの失敗で、コア全体を落とさない
            log.exception("記憶づくりで予期しないエラー")
