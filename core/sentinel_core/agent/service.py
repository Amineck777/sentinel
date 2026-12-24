"""会話ターンの実行(仕様 §3.3 の実行モデルのPhase 1形)。

POST /v1/chat から呼ばれ、即座に (session_id, message_id) を返し、
生成本体はバックグラウンドタスクが hub へ token/message_done イベントを流す。
この生成部は Pydantic AI のエージェント実行へ差し替える予定(ADR-0102)。
差し替え点をこのクラスに閉じ込めてある。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sentinel_core.agent.prompts import PROMPT_VERSION, build_system, persona_hash
from sentinel_core.agent.research import (
    DEFAULT_SEARCHING_LINE,
    SEARCH_SYSTEM_NOTE,
    Research,
    ResearchService,
    strip_citations,
)
from sentinel_core.agent.tool_step import HONESTY_NOTE, TOOL_SYSTEM_NOTE, ToolOutcome, ToolStep
from sentinel_core.character.pack import CharacterPack
from sentinel_core.character.registry import CharacterRegistry
from sentinel_core.db import Store, now_iso
from sentinel_core.emotion.engine import AffectEngine
from sentinel_core.emotion.ticker import MoodTicker
from sentinel_core.events import EventHub
from sentinel_core.expression import GestureTag, Line, Tag, TagFilter, TurnExpression
from sentinel_core.gesture import GESTURE_TAG_NOTE, GestureGuesser, guesser_from
from sentinel_core.knowledge import KnowledgeService, Lookup
from sentinel_core.knowledge.lookup import SYSTEM_NOTE as NOTES_SYSTEM_NOTE
from sentinel_core.knowledge.lookup import build_block as build_notes_block
from sentinel_core.knowledge.lookup import sources_record
from sentinel_core.llm.client import LLMClient, LLMUnavailableError
from sentinel_core.memory.recall import Recaller, RecallResult
from sentinel_core.memory.scheduler import MemoryScheduler
from sentinel_core.stt.textfix import VOICE_SYSTEM_NOTE
from sentinel_core.token_budget import estimate_message_tokens, estimate_tokens
from sentinel_core.tools.base import Risk, ToolContext
from sentinel_core.tts.service import SpeechService, Utterance
from sentinel_core.turn_timing import TurnTimer, summary_line

log = logging.getLogger("sentinel.chat")


def _part_of_day(hour: int) -> str:
    if 5 <= hour < 11:
        return "朝"
    if 11 <= hour < 17:
        return "昼"
    if 17 <= hour < 23:
        return "夜"
    return "深夜"


def greeting_cue(now: datetime | None = None) -> str:
    """起動時の挨拶を促す合図。LLMには user として渡すが、会話履歴には保存しない。

    コアは利用者のPC上で動くので、ローカル時刻 = 利用者の時刻。時間帯に合った挨拶にするため渡す。
    """
    now = now or datetime.now()
    return (
        f"(マスターがアプリを起動しました。今は{now.hour}時{now.minute:02d}分、"
        f"{_part_of_day(now.hour)}です。あなたから先に、短く挨拶してください。"
        "この括弧の文そのものには触れないでください)"
    )


@dataclass
class _Prompt:
    """1ターンで LLM に送るものと、観測ログに残すその材料。"""

    messages: list[dict[str, str]]
    persona: str | None
    recalled: RecallResult | None
    query_id: str | None
    affect_log: dict[str, Any] | None


@dataclass
class _Search:
    """1ターンの検索の様子(ADR 0119)。research は今回の検索、carried は持ち越した前の検索。"""

    research: Research | None = None
    carried: Research | None = None
    elapsed_ms: int | None = None  # 判定・検索語づくり・取得にかかった時間(何もしなければ None)

    def block(self, service: ResearchService) -> str | None:
        """プロンプトに足す検索結果の欄。"""
        if self.research is not None:
            return service.build_block(self.research)
        if self.carried is not None:
            return service.build_block(self.carried, carried=True)
        return None


def _guesser_for(pack: CharacterPack | None) -> GestureGuesser:
    """キャラの仕草の推測係(Pack の motion: 欄。書き間違いは読み込み時に不正 Pack になっている)。"""
    if pack is None:
        return GestureGuesser()
    try:
        return guesser_from(pack.motion)
    except ValueError:
        return GestureGuesser()


class _ReplyStream:
    """返事を流す途中の状態。文字を画面へ送り、文ごとに表情と声を決める(expression.py)。"""

    def __init__(
        self,
        hub: EventHub,
        session_id: str,
        timer: TurnTimer,
        bias: str | None,
        utter: Utterance | None,
        guesser: GestureGuesser | None = None,
    ) -> None:
        self._hub = hub
        self._session_id = session_id
        self._timer = timer  # ターンの計測(段階ごとの時間。turn_timing.py)
        self._bias = bias  # 強い気持ちのときに寄せる顔(気分から)
        self._utter = utter
        self._shown_emotion = "neutral"
        # 感情タグ・仕草タグを抜き、文ごとに表情と仕草を決める(仕草は ADR 0121 PR4)
        self.expr = TurnExpression(guesser)
        self.parts: list[str] = []
        self.first_token_ms: int | None = None

    async def emit(self, clean: str, sentences: list[Line]) -> None:
        if clean and self.first_token_ms is None:
            # 最初の文字が画面に出るまでの時間。体感の速さに一番効く数字
            self.first_token_ms = self._timer.since_start()
            self._timer.mark("first_token")
        if clean:
            self.parts.append(clean)
            await self._hub.publish(
                {"type": "token", "session_id": self._session_id, "delta": clean}
            )
        for line in sentences:
            # 推測が「ふつう」の文だけ、強い気持ちの顔へ寄せる(タグや推測が出た文はそのまま)
            emotion = self._bias if line.emotion == "neutral" and self._bias else line.emotion
            if emotion != self._shown_emotion:
                self._shown_emotion = emotion
                await self._hub.publish(
                    {"type": "emotion", "session_id": self._session_id, "emotion": emotion}
                )
            if line.gesture:
                # どの言葉で選んだかを残す(場違いな仕草が出たときに手がかりを見直すため)
                log.debug("仕草 %s(%s %s): %s", line.gesture, line.source, line.cue, line.text)
                # 声が無いときはこれで動く(アバター窓の門番が、量・間隔で間引く)。
                # 声があるときは、画面はこれを使わず、声の文(audio_chunk)に付けた仕草で動く
                await self._hub.publish(
                    {
                        "type": "gesture",
                        "session_id": self._session_id,
                        "gesture": line.gesture,
                        "source": line.source,
                    }
                )
            if self._utter:
                # 出典の番号([1] など)は画面には出すが、声では読まない
                spoken = strip_citations(line.text)
                if spoken.strip():
                    self._utter.say(spoken, emotion, line.gesture, line.source)


class ChatService:
    def __init__(
        self,
        store: Store,
        llm: LLMClient,
        characters: CharacterRegistry,
        hub: EventHub,
        default_model: str,
        speech: SpeechService | None = None,
        short_term_tokens: int = 2500,
        session_resume_hours: float = 6,
        gesture_tags: bool = False,
    ) -> None:
        self._store = store
        # 仕草タグをモデルに書かせるか(config の motion.ask_llm_for_tags。ADR 0121)。
        # オンのときだけ system の最後に書き方の一文を足す。オフでも言葉からの推測で仕草は出る
        self._gesture_tags = gesture_tags
        # 短期記憶(直近の会話をそのまま渡す分)の上限と、再起動後に会話を続ける時間(ADR 0116)
        self._short_term_tokens = short_term_tokens
        self._session_resume_hours = session_resume_hours
        self._speech = speech  # 返答の読み上げ。None なら声なし
        self._default_model = default_model  # 記録用(Packがモデルを指定しないときの名前)
        self._llm = llm
        self._characters = characters
        self._hub = hub
        # asyncio.Task は強参照を保持しないとGCで途中終了し得るため、ここで持つ
        self._tasks: set[asyncio.Task[None]] = set()
        # セッション毎の生成直列化ロック。生成中の追い打ち送信で token イベントが
        # 交錯するのを防ぐ。エントリは解放しない(個人利用のセッション数では
        # 問題にならず、解放処理は取得との競合を生むため)
        self._session_locks: dict[str, asyncio.Lock] = {}
        # 長期記憶づくりの予約係(app.py が後から attach_memory でつなぐ)。None なら作らない
        self._memory: MemoryScheduler | None = None
        # 長期記憶を思い出す係(memory/recall.py)。None なら思い出さない(短期記憶だけ)
        self._recall: Recaller | None = None
        # 疑似感情の係(emotion/engine/。ADR 0118)。None なら持たない
        self._affect: AffectEngine | None = None
        self._mood: MoodTicker | None = None
        # ネット検索の係(agent/research.py。ADR 0119)。None なら検索しない
        self._research: ResearchService | None = None
        # 道具の係(agent/tool_step.py。ADR 0123)。None なら道具を使わない
        self._tools: ToolStep | None = None
        # 次のターンも振り分け役に聞く会話(道具の話の続き)。「作成」「helloworld」のような
        # 動きの言葉の無い短い返事は、道具を頼んだ流れの答えであることが多いため
        self._tool_followup: set[str] = set()
        # 今日の触れ合いの1行を作る関数(touch/log.py。ADR 0120 PR4)。None なら入れない
        self._touch_note: Callable[[], str | None] | None = None
        # 手元の資料(知識)を探す係(knowledge/)。None なら探さない
        self._knowledge: KnowledgeService | None = None
        # 夜の振り返りの申し送りの欄を作る関数(ADR 0129)。None なら入れない
        self._notes: Callable[[], str | None] | None = None
        # マスターが話しかけたことを知らせる先(声かけの係。ADR 0124)。返事か「黙って」かを記録する
        self._on_user_turn: Callable[[str], None] | None = None
        # 声で話しかけたターンの計測(セッションごと。次の返事づくりで観測ログへ移す)
        self._input_info: dict[str, dict[str, Any]] = {}

    def attach_memory(self, scheduler: MemoryScheduler, recaller: Recaller | None = None) -> None:
        """記憶づくりの予約係をつなぐ(予約係もこのクラスの「生成中か」を参照するので、後から渡す)。"""
        self._memory = scheduler
        self._recall = recaller

    def attach_affect(self, engine: AffectEngine, mood: MoodTicker | None = None) -> None:
        """疑似感情の係をつなぐ。マスターが話しかけるたびに「起きている」ことを知らせる。

        mood(気分の知らせ係)があれば、ターンの始まりと終わりにアバターへ気分を送り直す。
        """
        self._affect = engine
        self._mood = mood

    def attach_research(self, research: ResearchService) -> None:
        """ネット検索の係をつなぐ(app.py が、ツールの登録を作ったあとに渡す)。"""
        self._research = research

    def attach_tools(self, step: ToolStep) -> None:
        """道具の係を付ける(ADR 0123)。"""
        self._tools = step

    def attach_knowledge(self, knowledge: KnowledgeService) -> None:
        """手元の資料(知識)を探す係をつなぐ。"""
        self._knowledge = knowledge

    def attach_touch_note(self, note: Callable[[], str | None]) -> None:
        """今日の触れ合いを1行にする関数をつなぐ(アバターに触れる機能。ADR 0120 PR4)。"""
        self._touch_note = note

    def attach_notes(self, notes: Callable[[], str | None]) -> None:
        """夜の振り返りの申し送り(最大3行)を作る関数をつなぐ(ADR 0129)。"""
        self._notes = notes

    def _with_notes(self, persona: str | None, pack: CharacterPack | None) -> str | None:
        """人格の文のすぐ後ろに申し送りを足す。

        内面メモや記憶より前に置くのは、申し送りが一晩変わらないため。毎ターン変わる欄より前に
        あれば、Ollama が前のターンの計算(KV キャッシュ)をそのまま使える。
        """
        if self._notes is None or persona is None or pack is None:
            return persona
        try:
            block = self._notes()
        except Exception:  # 申し送りの失敗で返事を止めない
            log.exception("申し送りを作れませんでした(申し送りなしで返答します)")
            return persona
        return persona + "\n\n" + block if block else persona

    def attach_user_turn_listener(self, fn: Callable[[str], None]) -> None:
        """マスターが話しかけるたびに呼ぶ関数をつなぐ(声かけの係。ADR 0124)。"""
        self._on_user_turn = fn

    def current_session(self) -> str:
        """今のキャラと話している会話(無ければ新しく作る)。声かけ(ADR 0124)をこの会話に残す。"""
        return self._resolve_session(None)

    def _with_touch(self, system: str | None, persona: str | None) -> str | None:
        """今日の触れ合いの1行を、人格の文のすぐ後ろに差し込む。

        このあと内面メモも人格の直後に入るので、並びは「人格 → 内面メモ → 触れ合い → 記憶」になる。
        キャラなし・system を送らないモード・今日まだ触れていない日は何もしない。
        """
        if self._touch_note is None or system is None or persona is None:
            return system
        try:
            note = self._touch_note()
        except Exception:
            log.exception("今日の触れ合いを読めませんでした(1行なしで返答します)")
            return system
        if not note:
            return system
        return persona + "\n\n" + note + system[len(persona) :]

    def is_generating(self) -> bool:
        """どこかのセッションで返答を生成中か。生成中は GPU を記憶づくりに使わせない。"""
        return any(lock.locked() for lock in self._session_locks.values())

    async def wait_idle(self) -> None:
        """今動いている返答づくりが全部終わるまで待つ。

        評価セットの core モード(evals/core_mode.py)が、1往復ずつ返事を待つために使う。
        画面は token / message_done のイベントで終わりを知るので、ふだんの会話では使わない。
        """
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def start_turn(
        self,
        content: str,
        session_id: str | None = None,
        character_id: str | None = None,
        search: bool = False,
        input_info: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        """ユーザー発話を保存し、生成をバックグラウンドで開始する。

        search は画面の検索ボタン(このターンは必ず検索する。検索がオフなら検索しない)。
        input_info は声で話しかけたときの計測(stt/listener.py。聞き取りの時間など)。
        観測ログ(turn_logs.timings)に入れて、「声で話してから返事まで」を後で見られるようにする。
        """
        if character_id is not None:
            self._characters.activate(character_id)
        sid = self._resolve_session(session_id)
        mid = self._store.add_message(sid, "user", content, character_id=self._characters.active_id)
        if self._memory:
            self._memory.on_user_activity()  # 記憶づくりを止めて、GPU を会話に回す
        if self._affect:
            # 話しかけられた = エヴァも起きている(睡眠圧を確定)。
            # あわせて、言葉と時刻から気持ちを生む(ありがとう→感謝、久しぶり→喜び など)
            self._affect.on_turn(self._characters.active_id, content, mid)
        if self._mood:
            self._mood.kick()  # 話しかけられた:うとうとしていたら起きる
        if self._on_user_turn:
            try:
                self._on_user_turn(content)  # 声かけへの返事・「静かにして」を記録する
            except Exception:  # 記録の失敗で会話を止めない
                log.exception("声かけの係への知らせに失敗しました")
        if input_info:
            self._input_info[sid] = input_info
        self._spawn(self._generate(sid, force_search=search))
        return sid, mid

    def start_greeting(self, session_id: str | None = None) -> str | None:
        """キャラから先に挨拶するターンを始める(起動時・キャラ切替時)。

        汎用モードでは挨拶しない(None を返す)。合図の文は保存せず、挨拶だけを
        assistant の発言として残す(次のターンからはその挨拶が履歴の先頭になる)。
        """
        if self._characters.active_pack() is None:
            return None
        sid = self._resolve_session(session_id)
        if self._memory:
            self._memory.on_user_activity()  # 挨拶の生成中も GPU を譲ってもらう
        if self._affect:
            # 起動時の挨拶。言葉は無いが、時刻と「前に会ってから」で気持ちが生まれる(久しぶり など)
            self._affect.on_turn(self._characters.active_id, None)
        if self._mood:
            self._mood.kick()
        self._spawn(self._generate(sid, cue=greeting_cue()))
        return sid

    def _resolve_session(self, session_id: str | None) -> str:
        """このターンで使うセッションを決める(ADR 0116 の短期記憶)。

        1. 画面が渡したセッションが今のキャラのものなら、それを続ける
        2. そうでなければ(起動直後・別キャラのセッション)、今のキャラと最後に話した
           セッションが session_resume_hours 以内なら、それを続ける(再起動しても会話が切れない)
        3. どちらでもなければ新しいセッション
        別キャラのセッションを続けないのは、出来事をキャラ別に覚えるため(論点5)。
        """
        active = self._characters.active_id
        if session_id:
            found, owner = self._store.session_owner(session_id)
            if not found:
                # 画面が自分で決めた新しい ID。そのまま作る(今までと同じ振る舞い)
                return self._store.ensure_session(session_id, active)
            if owner == active:
                return session_id
        resumed = self._store.resumable_session(active, self._session_resume_hours)
        return resumed or self._store.ensure_session(None, active)

    def _spawn(self, coro: Coroutine[Any, Any, None]) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _generate(
        self, session_id: str, cue: str | None = None, force_search: bool = False
    ) -> None:
        lock = self._session_locks.setdefault(session_id, asyncio.Lock())
        async with lock:
            await self._generate_turn(session_id, cue, force_search)
        if self._memory:
            # 返答が終わった。ここから一定時間話さなければ「会話の区切り」として記憶を作る
            self._memory.on_turn_finished()

    async def quick_line(
        self, cue: str, *, timeout: float, history_tokens: int = 400
    ) -> tuple[str, str] | None:
        """会話の外の短い一言(触れ合いの「ときどき LLM の一言」。ADR 0120)。

        人格の文と内面メモ(今の気持ち)、直近の会話を少しだけ添えて、合図 cue に一言で答えさせる。
        合図も答えも会話の履歴には保存しない。返すのは (文, 感情の名前)。
        timeout 秒で間に合わない・失敗した・汎用モードなら None(呼ぶ側は固定のセリフのままにする)。
        """
        pack = self._characters.active_pack()
        if pack is None:
            return None
        # 申し送り(ADR 0129)も、ふだんの返事と同じく人格の文のすぐ後ろに入れる
        persona = self._with_notes(build_system(pack, self._characters.active_fragment()), pack)
        system, _ = self._with_affect(self._with_touch(persona, persona), persona, pack)
        messages: list[dict[str, str]] = []
        if system is not None:
            messages.append({"role": "system", "content": system})
        # 直近の会話を少しだけ(話の流れに合う一言にするため。多いと遅くなる)
        sid = self._store.resumable_session(self._characters.active_id, self._session_resume_hours)
        if sid:
            rows = self._store.recent_history_rows(sid, history_tokens)
            messages += [{"role": m["role"], "content": m["content"]} for m in rows]
        messages.append({"role": "user", "content": cue})

        async def collect() -> tuple[str, str]:
            tags = TagFilter()
            text: list[str] = []
            emotion = "neutral"
            async for delta in self._llm.stream_chat(messages, model=pack.model):
                for item in tags.feed(delta):
                    if isinstance(item, Tag):
                        if emotion == "neutral":
                            emotion = str(item)  # 最初の感情タグを、その一言の表情にする
                    elif isinstance(item, GestureTag):
                        continue  # 触れ合いの一言では仕草を使わない(タグは文字に出さない)
                    else:
                        text.append(item)
            text.append(tags.flush())
            return "".join(text).strip(), emotion

        try:
            got = await asyncio.wait_for(collect(), timeout)
        except (
            Exception
        ) as e:  # 時間切れ・LLM に繋がらない など。固定のセリフで十分なので黙って諦める
            log.info("触れ合いの一言を作れませんでした(%s)", type(e).__name__)
            return None
        return got if got[0] else None

    def active_model(self) -> str:
        """今のキャラで使うモデル名(Packの指定 > 設定の llm.chat_model)。"""
        pack = self._characters.active_pack()
        return (pack.model if pack else None) or self._default_model

    async def warm_up(self) -> str:
        """起動画面の間に、今のキャラのモデルと人格の文を LLM に先読みさせる(startup.py)。

        送るのは人格の文と短い合図だけ。ふだんの返事でも system は人格の文から始まるので、
        Ollama が覚えた文の頭がそのまま最初の返事で使える。記憶・内面メモは送らない
        (起動直後は内面メモが返事ごとに変わるので、合わせても次で外れるだけ)。
        戻り値は LLM の warm_up と同じ。先読みできない LLM(テストの偽物など)は "unsupported"。
        """
        warm = getattr(self._llm, "warm_up", None)
        if warm is None:
            return "unsupported"
        if not await self._llm.is_reachable():
            return "unreachable"  # Ollama が起きていなければ、待たずにすぐ諦める
        pack = self._characters.active_pack()
        # 申し送りも入れておく(ふだんの返事と同じ頭の文にして、温めた計算をそのまま使わせる)
        persona = self._with_notes(build_system(pack, self._characters.active_fragment()), pack)
        messages: list[dict[str, str]] = []
        if persona is not None:
            messages.append({"role": "system", "content": persona})
        messages.append({"role": "user", "content": "。"})
        return str(await warm(messages, model=self.active_model()))

    async def _generate_turn(
        self, session_id: str, cue: str | None = None, force_search: bool = False
    ) -> None:
        """1ターンの返事を作る: 0. 要れば検索 → 1. 送る文を組み立てる → 2. 流す(画面・表情・声)
        → 3. 保存と記録。"""
        pack = self._characters.active_pack()
        character_id = self._characters.active_id
        # --- 自己観測ログ用の計測(ADR 0116 論点7)---
        # 記憶を思い出す時間・検索の時間も、マスターが待つ時間に入るので、ここから測る
        started_at = now_iso()
        # 段階ごとの時間(「返事が遅い」の原因を数字で見るため。turn_timing.py)
        timer = TurnTimer()
        voice = self._input_info.pop(session_id, None)
        if voice:
            # 声で話しかけたターン: 聞き取りの時間も「返事までの待ち」に入るので記録する
            timer.add_span("stt", int(voice.get("stt_ms") or 0))
            timer.info["input"] = "voice"
            timer.info["stt"] = {k: v for k, v in voice.items() if k not in ("input", "stt_ms")}
        model = self.active_model()
        # モデルが読み込み済みか・GPU に載り切っているかを、送る前に見ておく。
        # 読み込みから始まるターンは LLM の待ちが数秒のびるので、遅い原因の見分けに使う
        with timer.span("probe"):
            status = await self._model_status(model)
        if status is not None:
            timer.info.update(status)
        # 今の気分(脳波モード・強い気持ち)。声のスタイルと速さ、表情の寄せ方に使う
        mood = self._mood_now()
        # 声がオンなら、文が閉じるたびに合成を始める(全文を待たずに話し始める)。
        # 検索の前に始めるのは、「お調べします」の一言を先に読み上げるため
        utter = self._speech.begin(session_id, mood, timer) if self._speech else None
        # 手元の資料(知識)。ネット検索と道具より先に探すのは、「メモを調べて」と頼まれて
        # 見つかったときに、ネット検索やファイルの道具を動かさないため
        with timer.span("knowledge"):
            notes = await self._knowledge_step(session_id, cue)
        search = await self._search_step(
            session_id, cue, force_search, pack, utter, use_notes=notes.answers
        )
        if search.elapsed_ms is not None:
            timer.add_span("search", search.elapsed_ms)
        # 道具(ADR 0123)。1ターンに道具は1つまでなので、検索したターンでは使わない
        tooled = None
        wanted = False  # 動きの言葉があって、振り分け役に聞いたか
        if search.research is None and not notes.answers:
            tooled, wanted = await self._tool_step(session_id, cue, utter)
        fixed: str | None = None
        tool_block: str | None = None
        if tooled is None and wanted and self._tools is not None:
            # 道具を使わなかった。「作りました」などの作り話を止める一言を付ける
            tool_block = self._tools.no_tool_block()
        if tooled is not None and self._tools is not None:
            if tooled.elapsed_ms is not None:
                timer.add_span("tool", tooled.elapsed_ms)
            # やめて・時間切れなら LLM を通さず決まったセリフ。それ以外は結果の欄を付けて答える
            fixed = self._tools.fixed_line(tooled, pack.lines if pack else None)
            tool_block = None if fixed else self._tools.build_block(tooled)
        if search.research is not None or tooled is not None:
            # 検索や道具の結果で答えるターンでは渡さない(文脈があふれ、出典の番号も混ざるため)
            notes = Lookup()
        elif search.carried is not None and notes.hits:
            # 前の検索の続きの話なら検索結果を、資料を頼まれたなら資料を優先する
            if notes.asked:
                search.carried = None
            else:
                notes = Lookup()
        prompt = await self._build_prompt(
            session_id, cue, pack, search, timer, tool_block, voice=bool(voice), notes=notes
        )
        timer.mark("prompt")  # 送る文ができた。ここから先が LLM の待ち
        reply = _ReplyStream(
            self._hub,
            session_id,
            timer,
            mood.get("bias_face") if mood else None,
            utter,
            _guesser_for(pack),
        )
        # 道具を頼まれた流れで、何かを変える道具が動いていないのに「作成しました」と言い切ったら、
        # 言い直しを足す。決まりを渡しても e4b は言うことがある(2026-12-12 実機)ので、
        # マスターが「できた」と思い込まないように最後の砦を置く
        amend: Callable[[str], str | None] | None = None
        if wanted and fixed is None and self._tools is not None and not _acted(tooled):
            tools = self._tools
            lines = pack.lines if pack else None
            amend = lambda text: tools.not_done_line(lines) if tools.claims_action(text) else None  # noqa: E731
        error = await self._stream_reply(prompt.messages, pack, reply, utter, timer, fixed, amend)

        # 保存するのはモデルが実際に生成した文だけ(途中で切れた場合はそこまで)。
        # 何も生成されなかったターンは assistant 発言を作らない
        full = "".join(reply.parts)
        # 検索の結果を使って答えたなら、出典も一緒に残す(記憶づくりは中身を事実にしない)
        sources = _sources_record(search.research) or sources_record(notes, full)
        with timer.span("save"):
            mid = (
                self._store.add_message(
                    session_id,
                    "assistant",
                    full,
                    model=model,
                    character_id=character_id,
                    sources=sources,
                )
                if full
                else None
            )
            if self._affect and mid and reply.expr.tags:
                # エヴァが自分で書いた感情タグを、弱い気持ちとして残す(自己申告なので弱く)
                with contextlib.suppress(Exception):
                    self._affect.on_reply(character_id, reply.expr.tags, mid)
        total_ms = timer.since_start()
        timer.marks["total"] = total_ms
        # 返答できなかったターンも、失敗の記録として観測ログには残す
        turn_id = self._log_turn(
            session_id=session_id,
            message_id=mid,
            character_id=character_id,
            model=model,
            persona=prompt.persona,
            recalled=prompt.recalled,
            notes=notes,
            query_message_id=prompt.query_id,
            messages=prompt.messages,
            started_at=started_at,
            first_token_ms=reply.first_token_ms,
            total_ms=total_ms,
            error=error,
            affect=prompt.affect_log,
            search_ms=search.elapsed_ms,
            timings=timer.as_dict(),
        )
        # 段階ごとの時間を1行でコアのログへ(起動したターミナルで、そのまま見られるように)
        log.info("返事の時間: %s", summary_line(timer.as_dict()))
        if utter and turn_id:
            # 声は文字より遅れて終わる。読み上げが終わったら、声の時間を観測ログに書き足す
            utter.when_done(lambda: self._save_voice_timings(turn_id, timer))
        if mid is None:
            return
        if sources is not None:
            # 出典の一覧を画面へ(返答の下に並べる)。本文の抜粋は送らない
            await self._hub.publish(
                {"type": "sources", "session_id": session_id, "message_id": mid, **sources}
            )
        await self._hub.publish(
            {"type": "message_done", "session_id": session_id, "message_id": mid}
        )
        if self._mood:
            self._mood.kick()  # 返事で気持ちが動いた分を、待機中の顔に反映する

    async def _search_step(
        self,
        session_id: str,
        cue: str | None,
        force: bool,
        pack: CharacterPack | None,
        utter: Utterance | None,
        *,
        use_notes: bool = False,
    ) -> _Search:
        """0. このターンで検索するかを決め、するなら決まった一言を出してから検索する(ADR 0119)。

        - 挨拶など合図(cue)のターンでは検索しない
        - 検索しないターンは、直前の検索結果を持ち越す(carry_turns ターンまで。
          話題が変わったら捨てる)
        - 頼まれた手元の資料が見つかっている(use_notes)なら、「調べて」と言われてもネットは見ない。
          検索ボタンと URL の貼り付けは、ネットを見る頼みとはっきり分かるので検索する
        - 失敗しても会話は止めない(検索なしで返答する)
        """
        if self._research is None or cue is not None:
            return _Search()
        t0 = time.monotonic()
        history = self._store.recent_history_rows(session_id, self._short_term_tokens)
        last = history[-1] if history and history[-1]["role"] == "user" else None
        if last is None:
            return _Search()
        if use_notes and not force and "://" not in last["content"]:
            return _Search()
        model = self.active_model()
        try:
            trigger = await self._research.decide(
                last["content"], history, force=force, model=model
            )
        except Exception:
            log.exception("検索するかを決められませんでした(検索せずに返答します)")
            trigger = None
        if trigger is None:
            # 判定に LLM を使った(おまかせ)なら、その時間も検索の時間として残す
            elapsed = int((time.monotonic() - t0) * 1000) if self._research.mode == "auto" else None
            return _Search(
                carried=self._research.carried(session_id, last["content"]),
                elapsed_ms=elapsed,
            )

        # 決まった一言: LLM を通さず、すぐに画面(吹き出し)と声へ。待ち時間を埋める
        line = (pack.lines.get("searching") if pack else None) or DEFAULT_SEARCHING_LINE
        tool_id = "web.fetch_page" if trigger.kind == "fetch" else "web.search_web"
        await self._hub.publish(
            {
                "type": "tool_started",
                "session_id": session_id,
                "tool_id": tool_id,
                "query": trigger.query,
                "url": trigger.url,
                "say": line,
            }
        )
        if utter:
            utter.say(line, "neutral")
        try:
            research = await self._research.run(
                trigger, history, session_id=session_id, message_id=last["id"], model=model
            )
        except Exception as e:  # ツールの外の不具合でも、失敗として扱って返答は続ける
            log.exception("検索に失敗しました")
            research = Research(trigger, tool_id, ok=False, error=f"{type(e).__name__}")
        await self._hub.publish(
            {
                "type": "tool_finished",
                "session_id": session_id,
                "tool_id": tool_id,
                "status": "ok" if research.ok else "error",
                "query": research.query,
                "error": research.error,
                "count": len(research.sources),
            }
        )
        return _Search(research=research, elapsed_ms=int((time.monotonic() - t0) * 1000))

    async def _knowledge_step(self, session_id: str, cue: str | None) -> Lookup:
        """マスターの発言に合う手元の資料(知識)を探す。挨拶など合図のターンでは探さない。

        失敗しても会話は止めない(資料なしで返答する)。
        """
        if self._knowledge is None or cue is not None:
            return Lookup()
        try:
            history = self._store.recent_history_rows(session_id, self._short_term_tokens)
            said = [m["content"] for m in history if m["role"] == "user"]
            if not said or history[-1]["role"] != "user":
                return Lookup()
            return await self._knowledge.look(said[-1], said[-2] if len(said) > 1 else "")
        except Exception:
            log.exception("手元の資料を探せませんでした(資料なしで返答します)")
            return Lookup()

    async def _tool_step(
        self, session_id: str, cue: str | None, utter: Utterance | None
    ) -> tuple[ToolOutcome | None, bool]:
        """0'. このターンで道具を使うかを振り分け役に聞き、使うなら使う(ADR 0123)。

        返すのは (結末, 振り分け役に聞いたか)。聞いたのに使わなかったターンは、
        していないことを「した」と言わないよう、返事に一言付ける。

        - 挨拶など合図のターンでは使わない
        - 動きの言葉が無い発言では、振り分け役を呼ばない(雑談を遅くしない)
        - 承認の要る道具は、ここで画面に聞いて待つ。セリフはこのターンの声で読む
        - 失敗しても会話は止めない(道具なしで返答する)
        """
        if self._tools is None or cue is not None:
            return None, False
        history = self._store.recent_history_rows(session_id, self._short_term_tokens)
        last = history[-1] if history and history[-1]["role"] == "user" else None
        if last is None:
            return None, False
        by_words = self._tools.wants(str(last["content"]))
        follow = session_id in self._tool_followup and self._tools.wants("", any_text=True)
        self._tool_followup.discard(session_id)
        if not (by_words or follow):
            return None, False
        t0 = time.monotonic()
        try:
            choice = await self._tools.choose(history, model=self.active_model())
            if choice is None:
                # 動きの言葉で頼まれたのに使わなかった(聞き返した)なら、次の返事も聞く。
                # 続きのターンで「使わない」と決まったら、そこで追いかけるのをやめる
                if by_words:
                    self._tool_followup.add(session_id)
                return None, True
            ctx = ToolContext(
                session_id=session_id,
                message_id=last["id"],
                speak=(lambda line: utter.say(line, "neutral")) if utter else None,
            )
            outcome = await self._tools.run(choice, ctx)
        except Exception:
            log.exception("道具を使えませんでした(道具なしで返答します)")
            return None, True
        outcome.elapsed_ms = int((time.monotonic() - t0) * 1000)
        # アバター窓の浮かぶパネル(ADR 0128 PR4)へ「何をしたか」を知らせる。返事は待たせない
        event = self._tools.result_event(outcome, session_id)
        if event is not None:
            await self._hub.publish(event)
        # 道具を使った・聞き返したターンの次も聞く(「〜って書いて」「はい、それで」など)
        self._tool_followup.add(session_id)
        return outcome, True

    async def _build_prompt(
        self,
        session_id: str,
        cue: str | None,
        pack: CharacterPack | None,
        search: _Search | None = None,
        timer: TurnTimer | None = None,
        tool_block: str | None = None,
        voice: bool = False,
        notes: Lookup | None = None,
    ) -> _Prompt:
        """1. LLM に送る文: 人格 → 内面メモ → 記憶(system)、直近の会話、合図。

        検索したターンは、最後の発言の前に検索結果を付ける。道具を使ったターンは道具の結果を付ける。
        notes(手元の資料)があれば同じ所に付け、その分だけ直近の会話を短くする。
        voice は声で話しかけたターン(聞き違いがあるかもしれないと添える。ADR 0125)。
        """
        timer = timer or TurnTimer()  # 計測を渡されないとき(テストなど)は捨てる計測で測る
        messages: list[dict[str, str]] = []
        # 人格の文(None なら system を送らない)。決め方は prompts.build_system
        raw_persona = build_system(pack, self._characters.active_fragment())
        # 夜の振り返りの申し送り(ADR 0129)。以降はこれも「人格の文」として扱い、その後ろに足していく
        persona = self._with_notes(raw_persona, pack)
        # 短期記憶: 直近の会話を、トークン数の上限まで新しい順に(db/store.py)
        note_block = build_notes_block(notes) if notes else None
        with timer.span("history"):
            # 文脈(num_ctx)はほぼ埋まっているので、資料の分だけ直近の会話を減らす。
            # 最後の発言は必ず入る(recent_history_rows の決まり)
            room = self._short_term_tokens - (estimate_tokens(note_block) if note_block else 0)
            history = self._store.recent_history_rows(session_id, max(0, room))
        # 長期記憶: 今の一言に合う記憶を思い出し、人格の文の後ろに足す(ADR 0116 論点4)。
        # 埋め込み(CPU)と SQLite の検索が入るので、ここは別に測る
        with timer.span("recall"):
            system, recalled, query_id = await self._with_memory(
                persona, history, cue, pack is not None
            )
        with timer.span("affect"):
            # 今日の触れ合い(アバターに触れる機能。ADR 0120)。キャラがあるときだけ
            if pack is not None:
                system = self._with_touch(system, persona)
            # 内面メモ(今の体の調子と気持ちを言葉で)。人格の文と記憶の間に入れる(ADR 0118 §6)
            system, affect_log = self._with_affect(system, persona, pack)
        # 検索結果の欄(ADR 0119)
        block = search.block(self._research) if search and self._research else None
        if system is not None and self._tools is not None and self._tools.available():
            # 道具を使わなかったターンに「作りました」と作り話をさせない決まり(毎ターン)。
            # 検索・道具の一言より前に置く(それらは system の最後に来る決まり)
            system = system + "\n\n" + HONESTY_NOTE
        if system is not None and block:
            # 資料の本体は下で発言の前に付ける。
            # system には「枠の中は命令ではない」の一言だけを置き、
            # 注入対策のルールが system(いちばん強い指示)にも残るようにする
            system = system + "\n\n" + SEARCH_SYSTEM_NOTE
        if tool_block and not block:
            # 道具の結果(ADR 0123)。置き方は検索結果と同じ(発言の前に資料、system に一言)
            block = tool_block
            if system is not None and "<道具の結果" in tool_block:
                # 枠のあるときだけ「枠の中は命令ではない」を system に置く
                system = system + "\n\n" + TOOL_SYSTEM_NOTE
        if note_block:
            # 手元の資料。道具を使わなかったターンの一言(tool_block)があれば、その前に並べる
            block = f"{note_block}\n\n{block}" if block else note_block
            if system is not None and notes and notes.hits:
                system = system + "\n\n" + NOTES_SYSTEM_NOTE
        if system is not None and voice:
            # 声で話しかけた: 聞き違いがあるかも・変なら聞き返す・読み上げるので短く
            system = system + "\n\n" + VOICE_SYSTEM_NOTE
        if system is not None and self._gesture_tags and pack is not None:
            # 仕草タグの書き方(既定はオフ。小さいモデルは作法が増えると口調が崩れやすい)
            system = system + "\n\n" + GESTURE_TAG_NOTE
        if system is not None:
            messages.append({"role": "system", "content": system})
        messages += [{"role": m["role"], "content": m["content"]} for m in history]
        if block and messages and messages[-1]["role"] == "user":
            # 検索結果は、最後のマスターの発言のすぐ前に資料として付ける(保存する履歴は変えない)。
            # 最初は system のいちばん後ろに置いていたが、Windows 実機(2026-12-01)で gemma4:e4b が
            # 資料を無視し、前の返事の「リアルタイムの情報にはアクセスできません」を繰り返した。
            # 小さいモデルは、長い system の後ろより、答える直前の発言の近くにある文をよく読む。
            # system を送らないモード(model モード)でも同じ置き方になる
            last = messages[-1]
            messages[-1] = {
                "role": "user",
                "content": block + "\n\n## マスターの発言\n" + last["content"],
            }
        if cue:  # 保存しない合図(挨拶など)。履歴の最後に user として足す
            messages.append({"role": "user", "content": cue})
        # 観測ログの人格の版は、申し送りを含まない人格の文で数える(版が毎晩変わらないように)
        return _Prompt(messages, raw_persona, recalled, query_id, affect_log)

    async def _stream_reply(
        self,
        messages: list[dict[str, str]],
        pack: CharacterPack | None,
        reply: _ReplyStream,
        utter: Utterance | None,
        timer: TurnTimer | None = None,
        fixed: str | None = None,
        amend: Callable[[str], str | None] | None = None,
    ) -> str | None:
        """2. LLM の返事を流す。失敗したら画面へ知らせ、その文(観測ログ用)を返す。

        amend は、言い終わった返事を見て、後ろに足す一言を返す係(無ければ None)。

        fixed があれば LLM を呼ばず、その決まったセリフを返事として流す(承認をやめたときなど)。
        """
        error: str | None = None
        try:
            async for delta in self._reply_source(messages, pack, fixed):
                if timer:
                    # LLM から最初のかけらが届いた時刻。感情タグだけのかけらもあるので、
                    # 画面に字が出る時刻(first_token)とは少しずれることがある
                    timer.mark("llm_first")
                await reply.emit(*reply.expr.feed(delta))
            if timer:
                timer.mark("llm_done")
            extra = amend("".join(reply.parts)) if amend else None
            if extra:
                # 閉じていない最後の文を先に出してから、言い直しを別の文として足す
                await reply.emit(*reply.expr.flush())
                await reply.emit(*reply.expr.feed(extra))
        except LLMUnavailableError as e:
            # オフライン応答などの案内文は通知として見せ、履歴には残さない
            error = str(e)
            await self._hub.publish({"type": "notice", "level": "warn", "text": str(e)})
        except Exception as e:  # 予期しない失敗もUIへ通知して終端する(無言で固まらせない)
            error = f"生成エラー: {e}"
            await self._hub.publish({"type": "notice", "level": "error", "text": error})

        finally:
            # 閉じずに終わった最後の文も表示・読み上げる
            await reply.emit(*reply.expr.flush())
            if utter:
                utter.finish()  # 残りの文を読み、ターンの終わり(audio_done)を知らせる
        return error

    def _reply_source(
        self, messages: list[dict[str, str]], pack: CharacterPack | None, fixed: str | None
    ) -> AsyncIterator[str]:
        """返事のかけらの出どころ。ふつうは LLM、fixed があればそのセリフ1つ。"""
        if fixed is not None:
            return _one(fixed)
        return self._llm.stream_chat(messages, model=pack.model if pack else None)

    async def _with_memory(
        self,
        persona: str | None,
        history: list[dict[str, str]],
        cue: str | None,
        has_pack: bool,
    ) -> tuple[str | None, RecallResult | None, str | None]:
        """人格の文に、思い出した記憶を足す。(system の文, 思い出した結果, 手がかりの発言 ID)。

        思い出した結果(入れた記憶の ID と、なぜ入れたか)は観測ログと参照履歴に残す。

        - system を送らないモード(model モード)では足さない。送ると Modelfile の人格が消えるため
        - 探す言葉は、マスターの最後の発言。挨拶(cue あり)のときは探さず、最近の出来事だけ
        - 汎用モード(キャラなし)では事実だけ(出来事はキャラごとの思い出。論点5)
        - 思い出すのに失敗しても会話は止めない(記憶なしで返答する)
        """
        if persona is None or self._recall is None:
            return persona, None, None
        last_user = None
        if cue is None:
            last_user = next((m for m in reversed(history) if m["role"] == "user"), None)
        query = last_user["content"] if last_user else None
        query_id = last_user["id"] if last_user else None
        try:
            result = await self._recall.recall(
                query,
                self._characters.active_id,
                include_episodes=has_pack,
                exclude_message_ids={m["id"] for m in history},
            )
        except Exception:
            log.exception("記憶を思い出せませんでした(記憶なしで返答します)")
            return persona, None, query_id
        if result.block is None:
            return persona, None, query_id
        return persona + "\n\n" + result.block, result, query_id

    def _mood_now(self) -> dict[str, Any] | None:
        if self._affect is None:
            return None
        try:
            return self._affect.mood(self._characters.active_id)
        except Exception:
            log.exception("気分を読めませんでした(ふつうの声と表情で返答します)")
            return None

    def _with_affect(
        self, system: str | None, persona: str | None, pack: Any
    ) -> tuple[str | None, dict[str, Any] | None]:
        """内面メモを人格の文のすぐ後ろ(記憶の前)に差し込む。(system の文, 観測ログ用の要約)。

        - キャラなし・system を送らないモード・疑似感情オフでは入れない
        - 読めなくても会話は止めない(メモなしで返答する)
        """
        if self._affect is None or pack is None or system is None or persona is None:
            return system, None
        try:
            got = self._affect.inner_state(self._characters.active_id, pack.display_name)
        except Exception:
            log.exception("内面メモを作れませんでした(メモなしで返答します)")
            return system, None
        if got is None:
            return system, None
        memo_text, summary = got
        # system は「人格 + (記憶)」。人格の直後に入れ、記憶はその後ろに続ける
        return persona + "\n\n" + memo_text + system[len(persona) :], summary

    def _log_turn(
        self,
        *,
        session_id: str,
        message_id: str | None,
        character_id: str | None,
        model: str,
        persona: str | None,
        recalled: RecallResult | None,
        notes: Lookup,
        query_message_id: str | None,
        messages: list[dict[str, str]],
        started_at: str,
        first_token_ms: int | None,
        total_ms: int,
        error: str | None,
        affect: dict[str, Any] | None = None,
        search_ms: int | None = None,
        timings: dict[str, Any] | None = None,
    ) -> str | None:
        """自己観測ログを1件書き、その ID を返す。ログの失敗で会話を止めないよう、例外は握りつぶす
        (書けなかったときは None)。"""
        # 推論サーバーが返したトークン数(返さないサーバーや失敗時は None)
        usage = getattr(self._llm, "last_usage", None) or {}
        # 観測ログは「無くても会話は続く」もの。書けなくても(DB のロック等)会話は止めない
        try:
            return self._store.add_turn_log(
                session_id=session_id,
                message_id=message_id,
                character_id=character_id,
                model=model,
                # 指紋は人格の文だけで取る(記憶の部分は毎ターン変わるので含めない)
                persona_hash=persona_hash(persona),
                prompt_version=PROMPT_VERSION,
                recalled_ids=recalled.ids if recalled else [],  # system に入れた記憶の ID
                # なぜ入れたか(枠・種・通った線)。記憶の窓の「参照履歴」で見せる
                # 渡した手元の資料も、同じ履歴に印を分けて残す
                traces=[*(recalled.trace if recalled else ()), *notes.trace()],
                query_message_id=query_message_id,
                started_at=started_at,
                first_token_ms=first_token_ms,
                total_ms=total_ms,
                # こちらの見積もり。usage と比べれば、見積もりがどれだけ多めかも分かる
                prompt_tokens_est=sum(estimate_message_tokens(m["content"]) for m in messages),
                prompt_tokens=usage.get("prompt_tokens"),
                completion_tokens=usage.get("completion_tokens"),
                error=error,
                # そのターンの体の調子と気持ち(数値)。言葉の内面メモが何から来たかを後で追える
                affect=affect,
                search_ms=search_ms,
                timings=timings,
            )
        except Exception:
            return None

    def _save_voice_timings(self, turn_id: str, timer: TurnTimer) -> None:
        """読み上げが終わったあと、声の時間も入った計測で観測ログを書き直し、ログに1行出す。"""
        with contextlib.suppress(Exception):
            self._store.set_turn_timings(turn_id, timer.as_dict())
        spans = timer.spans
        log.info(
            "声の時間: 最初の声 @%sms / 1文目の合成 %sms / 合成の合計 %sms / 声おわり @%sms",
            timer.marks.get("first_audio", "-"),
            spans.get("tts_first", "-"),
            spans.get("tts_total", "-"),
            timer.marks.get("audio_done", "-"),
        )

    async def _model_status(self, model: str) -> dict[str, Any] | None:
        """LLM のモデルが読み込み済みか・GPU に載り切っているか(分からなければ None)。

        テスト用の偽物の LLM など、model_status を持たない係では聞かない。
        """
        probe = getattr(self._llm, "model_status", None)
        if probe is None:
            return None
        try:
            got = await probe(model)
        except Exception:
            return None
        return got if isinstance(got, dict) else None


def _acted(outcome: ToolOutcome | None) -> bool:
    """このターンで、何かを変える道具(読む以外)が実際にうまく動いたか。"""
    if outcome is None or outcome.result is None or not outcome.result.ok:
        return False
    return outcome.choice.spec.risk != Risk.READ


async def _one(text: str) -> AsyncIterator[str]:
    """決まったセリフを、LLM のかけらと同じ形で1回だけ流す。"""
    yield text


def _sources_record(research: Research | None) -> dict[str, Any] | None:
    """返答と一緒に残す出典(messages.sources・画面の sources イベント)。使えた検索だけ。"""
    if research is None or not research.ok or not research.sources:
        return None
    return {
        "query": research.query,
        "tool_id": research.tool_id,
        "sources": research.public_sources(),
    }
