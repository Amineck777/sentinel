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
from collections.abc import Coroutine
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sentinel_core.agent.prompts import PROMPT_VERSION, build_system, persona_hash
from sentinel_core.character.pack import CharacterPack
from sentinel_core.character.registry import CharacterRegistry
from sentinel_core.emotion.engine import AffectEngine
from sentinel_core.emotion.ticker import MoodTicker
from sentinel_core.events import EventHub
from sentinel_core.expression import TurnExpression
from sentinel_core.llm.client import LLMClient, LLMUnavailableError
from sentinel_core.memory.budget import estimate_message_tokens
from sentinel_core.memory.recall import Recaller, RecallResult
from sentinel_core.memory.scheduler import MemoryScheduler
from sentinel_core.memory.store import Store, now_iso
from sentinel_core.tts.service import SpeechService, Utterance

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


class _ReplyStream:
    """返事を流す途中の状態。文字を画面へ送り、文ごとに表情と声を決める(expression.py)。"""

    def __init__(
        self,
        hub: EventHub,
        session_id: str,
        t0: float,
        bias: str | None,
        utter: Utterance | None,
    ) -> None:
        self._hub = hub
        self._session_id = session_id
        self._t0 = t0
        self._bias = bias  # 強い気持ちのときに寄せる顔(気分から)
        self._utter = utter
        self._shown_emotion = "neutral"
        self.expr = TurnExpression()  # 感情タグを抜き、文ごとに表情を決める
        self.parts: list[str] = []
        self.first_token_ms: int | None = None

    async def emit(self, clean: str, sentences: list[tuple[str, str]]) -> None:
        if clean and self.first_token_ms is None:
            # 最初の文字が画面に出るまでの時間。体感の速さに一番効く数字
            self.first_token_ms = int((time.monotonic() - self._t0) * 1000)
        if clean:
            self.parts.append(clean)
            await self._hub.publish(
                {"type": "token", "session_id": self._session_id, "delta": clean}
            )
        for text, guessed in sentences:
            # 推測が「ふつう」の文だけ、強い気持ちの顔へ寄せる(タグや推測が出た文はそのまま)
            emotion = self._bias if guessed == "neutral" and self._bias else guessed
            if emotion != self._shown_emotion:
                self._shown_emotion = emotion
                await self._hub.publish(
                    {"type": "emotion", "session_id": self._session_id, "emotion": emotion}
                )
            if self._utter:
                self._utter.say(text, emotion)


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
    ) -> None:
        self._store = store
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

    def is_generating(self) -> bool:
        """どこかのセッションで返答を生成中か。生成中は GPU を記憶づくりに使わせない。"""
        return any(lock.locked() for lock in self._session_locks.values())

    def start_turn(
        self,
        content: str,
        session_id: str | None = None,
        character_id: str | None = None,
    ) -> tuple[str, str]:
        """ユーザー発話を保存し、生成をバックグラウンドで開始する。"""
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
        self._spawn(self._generate(sid))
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

    async def _generate(self, session_id: str, cue: str | None = None) -> None:
        lock = self._session_locks.setdefault(session_id, asyncio.Lock())
        async with lock:
            await self._generate_turn(session_id, cue)
        if self._memory:
            # 返答が終わった。ここから一定時間話さなければ「会話の区切り」として記憶を作る
            self._memory.on_turn_finished()

    def active_model(self) -> str:
        """今のキャラで使うモデル名(Packの指定 > 設定の llm.chat_model)。"""
        pack = self._characters.active_pack()
        return (pack.model if pack else None) or self._default_model

    async def _generate_turn(self, session_id: str, cue: str | None = None) -> None:
        """1ターンの返事を作る: 1. 送る文を組み立てる → 2. 流す(画面・表情・声)→ 3. 保存と記録。"""
        pack = self._characters.active_pack()
        character_id = self._characters.active_id
        # --- 自己観測ログ用の計測(ADR 0116 論点7)---
        # 記憶を思い出す時間も、マスターが待つ時間に入るので、ここから測る
        started_at = now_iso()
        t0 = time.monotonic()
        prompt = await self._build_prompt(session_id, cue, pack)
        model = self.active_model()
        # 今の気分(脳波モード・強い気持ち)。声のスタイルと速さ、表情の寄せ方に使う
        mood = self._mood_now()
        # 声がオンなら、文が閉じるたびに合成を始める(全文を待たずに話し始める)
        utter = self._speech.begin(session_id, mood) if self._speech else None
        reply = _ReplyStream(
            self._hub, session_id, t0, mood.get("bias_face") if mood else None, utter
        )
        error = await self._stream_reply(prompt.messages, pack, reply, utter)

        # 保存するのはモデルが実際に生成した文だけ(途中で切れた場合はそこまで)。
        # 何も生成されなかったターンは assistant 発言を作らない
        full = "".join(reply.parts)
        mid = (
            self._store.add_message(
                session_id, "assistant", full, model=model, character_id=character_id
            )
            if full
            else None
        )
        if self._affect and mid and reply.expr.tags:
            # エヴァが自分で書いた感情タグを、弱い気持ちとして残す(自己申告なので弱く)
            with contextlib.suppress(Exception):
                self._affect.on_reply(character_id, reply.expr.tags, mid)
        # 返答できなかったターンも、失敗の記録として観測ログには残す
        self._log_turn(
            session_id=session_id,
            message_id=mid,
            character_id=character_id,
            model=model,
            persona=prompt.persona,
            recalled=prompt.recalled,
            query_message_id=prompt.query_id,
            messages=prompt.messages,
            started_at=started_at,
            first_token_ms=reply.first_token_ms,
            total_ms=int((time.monotonic() - t0) * 1000),
            error=error,
            affect=prompt.affect_log,
        )
        if mid is None:
            return
        await self._hub.publish(
            {"type": "message_done", "session_id": session_id, "message_id": mid}
        )
        if self._mood:
            self._mood.kick()  # 返事で気持ちが動いた分を、待機中の顔に反映する

    async def _build_prompt(
        self, session_id: str, cue: str | None, pack: CharacterPack | None
    ) -> _Prompt:
        """1. LLM に送る文: 人格 → 記憶 → 内面メモ(system)、直近の会話、合図(cue)。"""
        messages: list[dict[str, str]] = []
        # 人格の文(None なら system を送らない)。決め方は prompts.build_system
        persona = build_system(pack, self._characters.active_fragment())
        # 短期記憶: 直近の会話を、トークン数の上限まで新しい順に(memory/store.py)
        history = self._store.recent_history_rows(session_id, self._short_term_tokens)
        # 長期記憶: 今の一言に合う記憶を思い出し、人格の文の後ろに足す(ADR 0116 論点4)
        system, recalled, query_id = await self._with_memory(
            persona, history, cue, pack is not None
        )
        # 内面メモ(今の体の調子と気持ちを言葉で)。人格の文と記憶の間に入れる(ADR 0118 §6)
        system, affect_log = self._with_affect(system, persona, pack)
        if system is not None:
            messages.append({"role": "system", "content": system})
        messages += [{"role": m["role"], "content": m["content"]} for m in history]
        if cue:  # 保存しない合図(挨拶など)。履歴の最後に user として足す
            messages.append({"role": "user", "content": cue})
        return _Prompt(messages, persona, recalled, query_id, affect_log)

    async def _stream_reply(
        self,
        messages: list[dict[str, str]],
        pack: CharacterPack | None,
        reply: _ReplyStream,
        utter: Utterance | None,
    ) -> str | None:
        """2. LLM の返事を流す。失敗したら画面へ知らせ、その文(観測ログ用)を返す。"""
        error: str | None = None
        try:
            async for delta in self._llm.stream_chat(messages, model=pack.model if pack else None):
                await reply.emit(*reply.expr.feed(delta))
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
        query_message_id: str | None,
        messages: list[dict[str, str]],
        started_at: str,
        first_token_ms: int | None,
        total_ms: int,
        error: str | None,
        affect: dict[str, Any] | None = None,
    ) -> None:
        """自己観測ログを1件書く。ログの失敗で会話を止めないよう、例外は握りつぶす。"""
        # 推論サーバーが返したトークン数(返さないサーバーや失敗時は None)
        usage = getattr(self._llm, "last_usage", None) or {}
        # 観測ログは「無くても会話は続く」もの。書けなくても(DB のロック等)会話は止めない
        with contextlib.suppress(Exception):
            self._store.add_turn_log(
                session_id=session_id,
                message_id=message_id,
                character_id=character_id,
                model=model,
                # 指紋は人格の文だけで取る(記憶の部分は毎ターン変わるので含めない)
                persona_hash=persona_hash(persona),
                prompt_version=PROMPT_VERSION,
                recalled_ids=recalled.ids if recalled else [],  # system に入れた記憶の ID
                # なぜ入れたか(枠・種・通った線)。記憶の窓の「参照履歴」で見せる
                traces=recalled.trace if recalled else (),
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
            )
