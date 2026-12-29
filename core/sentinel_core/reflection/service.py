"""夜の振り返りの係(ADR 0129)。いつ始めるかを見張り、6つの手順を順に進める。

いつ始めるか(check_seconds ごとに Python の計算だけで見る。LLM は呼ばない):
- night  : 就寝時刻〜起床時刻の間で、操作も会話も idle_minutes(30分)無い
- catchup: 夜に動けなかった(PC を切っていた)日の翌日、catchup_idle_minutes(20分)空いた
- 途中で止まった回があれば、上のどちらかの条件で続きから進める
- manual : 歯車の「今すぐ振り返る」(条件を見ずに始める)

手順(runs.py の STEPS の順): 読み返す → 記憶を片付ける → ぶれを測る → ぶれを直す →
学習データの候補を貯める → 今日の振り返りを書く。
手順ごとに結果を DB に書くので、マスターが話しかけて止めても、済んだ手順はやり直さない。
GPU を使う手順は記憶づくりと同じ鍵を取り、同時に1つだけにする。
1晩にかける時間は max_minutes(40分)まで。止めて続けた分も足し、超えたら残りは省く。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from sentinel_core.agent.prompts import build_system
from sentinel_core.character.pack import CharacterPack
from sentinel_core.character.registry import CharacterRegistry
from sentinel_core.db import Store
from sentinel_core.evals.cases import CaseError, EvalCase, load_cases
from sentinel_core.evals.rules import StyleRules, load_rules
from sentinel_core.events import EventHub
from sentinel_core.llm.client import LLMClient, LLMUnavailableError
from sentinel_core.reflection import diary, llm_calls, lora, measure, notes
from sentinel_core.reflection.config import ReflectionConfig, ReflectionSettings
from sentinel_core.reflection.days import (
    day_of,
    day_start,
    from_iso,
    is_night,
    parse_hhmm,
    to_iso,
)
from sentinel_core.reflection.gather import Digest, gather
from sentinel_core.reflection.runs import STEPS, Run, RunStore

log = logging.getLogger("sentinel.reflection")

# kv: 小テストで次に使うケースの位置(毎晩ずらして、5晩くらいで dev を一巡する)
PROBE_OFFSET_KEY = "reflection.probe_offset"
# 途中で止まった回を、この時間を過ぎたら続けずに締める(古い材料で手順を進めない)
STALE_HOURS = 48
# 7晩の平均を出すのに見る回の数
AVERAGE_NIGHTS = 7


def local_now() -> datetime:
    return datetime.now().astimezone()


class _Chat(Protocol):
    def is_generating(self) -> bool: ...


class _Memory(Protocol):
    @property
    def lock(self) -> asyncio.Lock: ...

    async def run_pending(self) -> dict[str, int]: ...

    async def infer_backlog(self, seconds: float) -> int | None: ...


class _Organizer(Protocol):
    def done_since(self, stamp: str) -> bool: ...

    async def run(self, trigger: str = "manual") -> dict[str, Any]: ...


class _Exporter(Protocol):
    async def run_nightly(self) -> dict[str, Any] | None: ...


class _Knowledge(Protocol):
    async def run_nightly(self) -> dict[str, Any] | None: ...


class Paused(Exception):
    """チャットが始まったので、手順の途中で止める(続きは次に空いたとき)。"""


@dataclass
class _Ctx:
    """1回の実行(止めて続けるたびに作り直す)で使う材料。"""

    run: Run
    pack: CharacterPack
    persona: str | None
    digest: Digest
    day: date
    rules: StyleRules | None
    cases: list[EvalCase]


class ReflectionService:
    def __init__(
        self,
        store: Store,
        characters: CharacterRegistry,
        chat: _Chat,
        memory: _Memory,
        llm: LLMClient,
        cfg: ReflectionConfig,
        *,
        data_dir: Path,
        organizer: _Organizer | None = None,
        exporter: _Exporter | None = None,
        knowledge: _Knowledge | None = None,
        hub: EventHub | None = None,
        presence_idle: Callable[[datetime], float | None] = lambda now: None,
        wake_time: str = "07:00",
        bed_time: str = "24:00",
        judge_model: str | None = None,
        clock: Callable[[], datetime] = local_now,
    ) -> None:
        self._store = store
        self._characters = characters
        self._chat = chat
        self._memory = memory
        self._organizer = organizer
        self._exporter = exporter
        self._knowledge = knowledge
        self._llm = llm
        self._cfg = cfg
        self._hub = hub
        # シェルから届いた「最後に操作してから何分」(分からなければ None。声かけの係が持っている)
        self._presence_idle = presence_idle
        # 夜の時間帯は、疑似感情の生活リズム(affect.wake_time / bed_time)と同じ値を使う
        self._wake = parse_hhmm(wake_time, "07:00")
        self._bed = parse_hhmm(bed_time, "24:00")
        # 審査役のモデル(評価セットと同じ eval.judge.ollama_model)。人格を焼き込んだ eva ではなく
        # 土台のモデルにする(自分で自分を採点しないため)。None なら今のキャラのモデル
        self._judge_model = judge_model
        self._clock = clock
        self.settings = ReflectionSettings(store, data_dir)
        self.runs = RunStore(store.path)
        self.notes = notes.NoteStore(store.path)
        self.candidates = lora.CandidateStore(store.path)
        self._started_at = clock()
        self._task: asyncio.Task[None] | None = None
        self._job: asyncio.Task[dict[str, Any]] | None = None
        self._current_step: str | None = None
        self._pause_requested = False
        self._after: Callable[[], Awaitable[None]] | None = None

    def attach_after(self, after: Callable[[], Awaitable[None]]) -> None:
        """振り返りが最後まで終わったときに呼ぶもの(記憶のバックアップ。ADR 0131)。"""
        self._after = after

    # --- 起動と終了 ---

    def start(self) -> None:
        if self._task is None and self._cfg.check_seconds > 0:
            self._task = asyncio.get_running_loop().create_task(self._loop())

    async def aclose(self) -> None:
        for t in (self._task, self._job):
            if t and not t.done():
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await t
        self._task = None

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self._cfg.check_seconds)
            try:
                await self.tick()
            except Exception:  # 見張りの失敗でコアを落とさない(次の見張りでまた試す)
                log.exception("夜の振り返りの見張りで予期しないエラー")

    # --- 外からの知らせ ---

    def on_user_activity(self) -> None:
        """マスターが話しかけた(記憶づくりの係から転送される)。動いている振り返りを止める。"""
        if self._job and not self._job.done():
            # 「話しかけられて止めた」印。終了処理で止めたときと見分ける(こちらは続きを待つ)
            self._pause_requested = True
            self._job.cancel()

    @property
    def running(self) -> bool:
        return self._job is not None and not self._job.done()

    def handles_memory(self) -> bool:
        """記憶の重い仕事(関係の推測・整理係)を任せてよいか。

        振り返りが動かない設定・汎用モードでは False(任せると、いつまでも片付かないため)。
        """
        return (
            self._cfg.check_seconds > 0
            and self.settings.enabled()
            and self._characters.active_pack() is not None
        )

    # --- いつ始めるか ---

    def _idle_minutes(self, now: datetime, cid: str | None) -> float:
        """操作も会話も無い分数。シェルの知らせが無ければ会話だけで見る。"""
        last = self._store.last_message_at(cid)
        chat_idle = (now - last).total_seconds() / 60 if last else float("inf")
        pc_idle = self._presence_idle(now)
        return chat_idle if pc_idle is None else min(chat_idle, pc_idle)

    def due(self, now: datetime | None = None) -> str | None:
        """今始めるなら、そのきっかけ(night / catchup / resume)。始めないなら None。"""
        now = now or self._clock()
        pack = self._characters.active_pack()
        if pack is None or not self.settings.enabled() or self.running:
            return None  # 汎用モード(人格が無い)では振り返らない
        if self._chat.is_generating():
            return None
        if now - self._started_at < timedelta(minutes=self._cfg.startup_grace_minutes):
            return None
        idle = self._idle_minutes(now, pack.id)
        night = is_night(now, self._bed, self._wake)
        need = self._cfg.idle_minutes if night else self._cfg.catchup_idle_minutes
        if idle < need:
            return None
        if self.runs.unfinished(pack.id) is not None:
            return "resume"
        today = day_of(now, self._cfg.day_boundary_hour)
        if night:
            if self.runs.has_day(pack.id, today.isoformat()):
                return None
            return "night" if self._has_new(pack.id, to_iso(now)) else None
        # 昼: 前の日の分が無く、前の日の区切りより前に新しい会話があれば、その分を行う
        yesterday = today - timedelta(days=1)
        if self.runs.has_day(pack.id, yesterday.isoformat()):
            return None
        until = to_iso(day_start(today, self._cfg.day_boundary_hour))
        return "catchup" if self._has_new(pack.id, until) else None

    def _has_new(self, cid: str, until: str) -> bool:
        """前の回の続きから until までに、エヴァの返事が1つでもあるか。"""
        since = self.runs.cursor(cid) or "0000"
        with contextlib.closing(self._store._connect()) as c:
            r = c.execute(
                "SELECT 1 FROM messages WHERE character_id=? AND role='assistant' "
                "AND created_at >= ? AND created_at < ? LIMIT 1",
                (cid, since, until),
            ).fetchone()
        return r is not None

    async def tick(self) -> dict[str, Any] | None:
        trigger = self.due()
        if trigger is None:
            return None
        return await self.run(trigger)

    # --- 本体 ---

    def _open_run(self, trigger: str, now: datetime, cid: str) -> Run:
        """続きの回があればそれを、無ければ新しい回を作る。"""
        if trigger == "resume":
            run = self.runs.unfinished(cid)
            if run is not None:
                if now - from_iso(run.started_at) > timedelta(hours=STALE_HOURS):
                    self.runs.mark_stale(run, to_iso(now))
                else:
                    run.status = "running"
                    return run
        today = day_of(now, self._cfg.day_boundary_hour)
        if trigger == "catchup":
            day = today - timedelta(days=1)
            covered_to = to_iso(day_start(today, self._cfg.day_boundary_hour))
        else:
            day = today
            covered_to = to_iso(now)
        return self.runs.create(
            character_id=cid,
            day=day.isoformat(),
            trigger="night" if trigger == "resume" else trigger,
            covered_from=self.runs.cursor(cid),
            covered_to=covered_to,
            now=to_iso(now),
        )

    async def run(self, trigger: str = "manual") -> dict[str, Any]:
        """振り返りを1回(または続きを)進める。戻り値は {"status", "run"}。

        manual は条件を見ずに始める(続きの回があれば、まずその続きを進める)。
        """
        pack = self._characters.active_pack()
        if pack is None:
            return {"status": "skipped", "reason": "no_character"}
        if self.running:
            return {"status": "skipped", "reason": "running"}
        if self._chat.is_generating():
            return {"status": "skipped", "reason": "busy"}
        now = self._clock()
        if trigger == "manual" and self.runs.unfinished(pack.id) is not None:
            trigger = "resume"
        run = self._open_run(trigger, now, pack.id)
        self._pause_requested = False
        # 別のタスクにするのは、話しかけられたとき on_user_activity からこれだけを止めるため
        self._job = asyncio.get_running_loop().create_task(self._execute(run, pack))
        try:
            status = await self._job
        finally:
            self._job = None
            self._current_step = None
        if self._after is not None and status["status"] == "done":
            try:
                await self._after()
            except Exception:  # 振り返りは済んでいるので、後の仕事の失敗で失敗にしない
                log.exception("夜の振り返りのあとの仕事で予期しないエラー")
        got = self.runs.get(run.id)
        return {**status, "run": got.to_json() if got else None}

    async def _execute(self, run: Run, pack: CharacterPack) -> dict[str, Any]:
        t0 = time.monotonic()
        base_ms = run.elapsed_ms
        await self._publish(run, "running")

        def remember(status: str, error: str | None = None) -> None:
            run.elapsed_ms = base_ms + int((time.monotonic() - t0) * 1000)
            run.status = status
            if error:
                run.error = error
            if status in ("done", "failed"):
                run.finished_at = to_iso(self._clock())
            self.runs.save(run, to_iso(self._clock()))

        try:
            ctx = await asyncio.to_thread(self._context, run, pack)
            while (step := run.next_step()) is not None:
                spent = base_ms + (time.monotonic() - t0) * 1000
                if spent > self._cfg.max_minutes * 60_000:
                    run.steps[step] = "skipped"  # 時間切れ。残りの手順は省く
                    run.stats.setdefault("notes_run", []).append(f"時間切れで「{step}」を省いた")
                    continue
                if self._chat.is_generating():
                    raise Paused
                self._current_step = step
                await self._publish(run, "running", step)
                result = await self._STEP_FUNCS[step](self, ctx)
                run.steps[step] = result
                remember("running")
            remember("done")
            await self._publish(run, "done")
            log.info("夜の振り返りが終わりました(%s、%d 秒)", run.day, run.elapsed_ms // 1000)
            return {"status": "done"}
        except (asyncio.CancelledError, Paused) as e:
            remember("paused")
            if isinstance(e, asyncio.CancelledError) and not self._pause_requested:
                raise  # 終了処理で止められた。続きは次の起動で(記録は paused で残した)
            await self._publish(run, "paused")
            log.info("話しかけられたので、夜の振り返りを止めました(続きは次に空いたとき)")
            return {"status": "paused"}
        except LLMUnavailableError as e:
            # 推論サーバーに届かない。続きは次に空いたときにまた試す
            remember("paused", f"LLM に接続できません: {e}")
            await self._publish(run, "paused")
            return {"status": "paused", "error": str(e)}
        except Exception as e:  # 振り返りの失敗でコアを落とさない。記録に残して終わる
            log.exception("夜の振り返りで予期しないエラー")
            remember("failed", f"{type(e).__name__}: {e}")
            await self._publish(run, "failed")
            return {"status": "failed", "error": str(e)}

    def _context(self, run: Run, pack: CharacterPack) -> _Ctx:
        """手順の材料(DB を読むので別のスレッドで動かす)。"""
        end = from_iso(run.covered_to)
        recent_from = max(
            run.covered_from or "0000",
            to_iso(end - timedelta(hours=self._cfg.lookback_hours)),
        )
        digest = gather(
            self._store.path,
            pack.id,
            run.covered_from,
            run.covered_to,
            recent_from,
            self._cfg.lora_context_turns,
        )
        rules: StyleRules | None = None
        cases: list[EvalCase] = []
        if pack.root is not None:
            try:
                rules = load_rules(pack.root)
            except (OSError, ValueError) as e:
                log.warning("口調ルールを読めませんでした(機械の判定なしで振り返ります): %s", e)
            cases_dir = pack.root / "evals" / "cases"
            if cases_dir.is_dir():
                try:
                    cases = load_cases(cases_dir)
                except (CaseError, OSError) as e:
                    log.warning("評価ケースを読めませんでした(小テストなしで振り返ります): %s", e)
        return _Ctx(
            run=run,
            pack=pack,
            persona=build_system(pack, pack.system_fragment),
            digest=digest,
            day=date.fromisoformat(run.day),
            rules=rules,
            cases=cases,
        )

    # --- 手順 ---

    async def _step_read(self, ctx: _Ctx) -> str:
        """1. 読み返す: 数字を記録に残す(LLM なし)。"""
        ctx.run.stats["read"] = ctx.digest.stats
        ctx.run.stats["read"]["recent_replies"] = len(ctx.digest.replies)
        return "done"

    async def _step_memory(self, ctx: _Ctx) -> str:
        """2. 記憶を片付ける: 記憶づくりの積み残し → たまった関係の推測 → 整理係を1回
        (今日まだ動いていなければ)→ 記憶の書き出し(書き出し先を決めてあれば、変わった分だけ)
        → 手元の資料の読み直し(フォルダを選んであれば、変わった分だけ)。

        推測と整理係は、合わせて memory_minutes 分まで。残りは次の夜に続ける
        (済んだ記憶・済んだ組には印が付いているので、二度は聞かない)。
        それぞれが自分で記憶づくりの鍵を取る。
        """
        made = await self._memory.run_pending()
        out: dict[str, Any] = {"made": {k: v for k, v in made.items() if v}}
        deadline = time.monotonic() + self._cfg.memory_minutes * 60
        # 推測がたまっていても整理係の番が回るように、推測は半分の時間まで
        out["inferred"] = await self._memory.infer_backlog(self._cfg.memory_minutes * 60 / 2)
        out["organizer"] = await self._organize(deadline, out)
        ctx.run.stats["memory"] = out
        if self._chat.is_generating():
            raise Paused  # 記憶づくりは話しかけられると黙って止まるので、ここで気づく
        if self._exporter is not None:
            # 片付けた後の記憶を書き出すため最後に行う。LLM は使わないので数秒で終わる
            try:
                exported = await self._exporter.run_nightly()
                out["export"] = (
                    "off" if exported is None else exported["written"] + exported["removed"]
                )
            except Exception:
                # 外付けドライブが外れているなどで書けなくても、振り返りの残りは続ける
                log.exception("記憶の書き出しに失敗しました")
                out["export"] = "failed"
        if self._knowledge is not None:
            try:
                got = await self._knowledge.run_nightly()
                out["knowledge"] = "off" if got is None else got["read"] + got["removed"]
            except Exception:
                log.exception("手元の資料の読み直しに失敗しました")
                out["knowledge"] = "failed"
            if self._chat.is_generating():
                raise Paused
        return "done"

    async def _organize(self, deadline: float, out: dict[str, Any]) -> str:
        """整理係を、deadline まで1回動かす。結果の印を返し、件数は out に足す。"""
        if self._organizer is None:
            return "off"
        today = day_of(self._clock(), self._cfg.day_boundary_hour)
        if self._organizer.done_since(to_iso(day_start(today, self._cfg.day_boundary_hour))):
            return "not_due"  # 昼の「今すぐ整理」などで、今日はもう済んでいる
        try:
            res = await asyncio.wait_for(
                self._organizer.run("night"), max(1.0, deadline - time.monotonic())
            )
        except TimeoutError:
            return "timeout"  # 済んだ組の結果は保存してある
        out["organizer_counts"] = {k: v for k, v in (res.get("counts") or {}).items() if v}
        return str(res.get("status"))

    async def _step_measure(self, ctx: _Ctx) -> str:
        """3. ぶれを測る: 機械の判定・審査役・小テスト。"""
        replies = ctx.digest.replies
        problems = measure.check_rules(replies, ctx.rules)
        rules_sum = measure.rule_summary(problems)
        picked = measure.pick_for_judge(replies, problems, self._cfg.judge_samples, ctx.run.id)
        async with self._memory.lock:
            scores = await measure.judge_replies(
                self._llm,
                self._judge_model or ctx.pack.model,
                ctx.persona,
                picked,
                self._cfg.llm_timeout_sec,
            )
            if self._chat.is_generating():
                raise Paused
            probe = await self._probe(ctx, with_notes=True)
        judge_sum = measure.judge_summary(scores, self._cfg.judge_low_score)
        probe_json = probe.to_json() if probe else None
        avg7 = self._probe_average(ctx.run.character_id, ctx.run.id)
        drift = measure.find_drift(
            rules_sum,
            judge_sum,
            probe_json,
            avg7,
            rule_rate=self._cfg.drift_rule_rate,
            judge_count=self._cfg.drift_judge_count,
            probe_drop=self._cfg.drift_probe_drop,
        )
        # 返事ごとの結果(手順5の候補選びに使う。文は持たず ID と違反の種類・点だけ)
        per_reply: dict[str, dict[str, Any]] = {
            mid: {"problems": kinds} for mid, kinds in problems.items() if kinds
        }
        for mid, score in scores.items():
            per_reply.setdefault(mid, {"problems": problems.get(mid, [])}).update(score)
        ctx.run.stats["measure"] = {
            "rules": rules_sum,
            "judge": judge_sum,
            "probe": probe_json,
            "probe_avg7": avg7,
            "drift": drift,
            "per_reply": per_reply,
        }
        if probe is not None:
            self._advance_probe_offset(len(probe.ids))
        return "done"

    def _probe_set(self, ctx: _Ctx) -> list[EvalCase]:
        """今夜の小テストのケース(止めて続けても同じものを使うため、回の記録に残す)。"""
        saved = ctx.run.stats.get("probe_ids")
        if saved:
            by_id = {c.id: c for c in ctx.cases}
            return [by_id[i] for i in saved if i in by_id]
        offset = int(self._store.get_state(PROBE_OFFSET_KEY) or 0)
        picked = measure.probe_cases(ctx.cases, offset, self._cfg.probe_cases)
        ctx.run.stats["probe_ids"] = [c.id for c in picked]
        return picked

    def _advance_probe_offset(self, n: int) -> None:
        offset = int(self._store.get_state(PROBE_OFFSET_KEY) or 0)
        self._store.set_state(PROBE_OFFSET_KEY, str(offset + n))

    async def _probe(
        self, ctx: _Ctx, *, with_notes: bool, extra: str | None = None
    ) -> measure.ProbeResult | None:
        """小テストを1回。with_notes なら今の申し送りを入れ、extra は試す申し送りの1行。"""
        cases = self._probe_set(ctx)
        if not cases or ctx.rules is None:
            return None
        lines = self._note_lines(ctx.run.character_id) if with_notes else []
        if extra:
            lines = [*lines, extra]
        system = ctx.persona
        block = notes.note_block(lines)
        if system is not None and block:
            system = system + "\n\n" + block
        return await measure.run_probe(
            self._llm, ctx.pack.model, system, cases, ctx.rules, self._cfg.llm_timeout_sec
        )

    def _probe_average(self, cid: str | None, skip_id: str) -> float | None:
        rates = [
            float(r.stats["measure"]["probe"]["rate"])
            for r in self.runs.recent(cid, AVERAGE_NIGHTS + 1)
            if r.id != skip_id
            and r.status == "done"
            and (r.stats.get("measure") or {}).get("probe")
            and r.stats["measure"]["probe"].get("rate") is not None
        ][:AVERAGE_NIGHTS]
        return round(sum(rates) / len(rates), 1) if rates else None

    async def _step_fix(self, ctx: _Ctx) -> str:
        """4. ぶれを直す: 申し送りを1つ試し、良くなれば使う。長引くものは手直しを提案する。"""
        if not self.settings.notes_enabled():
            return "skipped"
        drift = (ctx.run.stats.get("measure") or {}).get("drift") or []
        now = self._clock()
        cid = ctx.run.character_id
        active = {n.kind: n for n in self.notes.active(cid, now)}
        out: dict[str, Any] = {"renewed": [], "tried": None, "proposals": []}
        new_kind: dict[str, str] | None = None
        for d in drift:
            kind = d["kind"]
            if kind in notes.PROPOSAL_ONLY:
                text = "価値観・境界についての書き方を、人格の文で見直してはどうでしょうか"
                pid = self.notes.propose(
                    character_id=cid, kind=kind, text=text, reason=d["reason"],
                    run_id=ctx.run.id, now=now,
                )  # fmt: skip
                if pid:
                    out["proposals"].append(pid)
                continue
            if kind in active:
                note = active[kind]
                self.notes.renew(note.id, now, self._cfg.note_days)
                out["renewed"].append(kind)
                if notes.needs_proposal(
                    note, now, self._cfg.proposal_after_renewals - 1, self._cfg.proposal_after_days
                ):
                    pid = self.notes.propose(
                        character_id=cid,
                        kind=kind,
                        text=notes.proposal_text(note.text),
                        reason=f"申し送り「{note.text}」が続いている({d['reason']})",
                        run_id=ctx.run.id,
                        now=now,
                    )
                    if pid:
                        out["proposals"].append(pid)
                continue
            # 1晩に試す申し送りは1つ。1週間以内に試して駄目だった種類は、毎晩くり返さない
            if (
                new_kind is None
                and notes.note_text(kind, ctx.rules) is not None
                and not self.notes.tried_recently(cid, kind, now - timedelta(days=7))
            ):
                new_kind = d
        if new_kind is not None and len(active) < self._cfg.note_max_lines:
            out["tried"] = await self._try_note(ctx, new_kind, now)
        ctx.run.stats["fix"] = out
        return "done"

    async def _try_note(self, ctx: _Ctx, d: dict[str, str], now: datetime) -> dict[str, Any]:
        """申し送りの前後で小テストを比べ、良くなっていれば使う。結果は採否どちらも残す。"""
        kind = d["kind"]
        text = notes.note_text(kind, ctx.rules)
        assert text is not None
        async with self._memory.lock:
            before = await self._probe(ctx, with_notes=True)
            if self._chat.is_generating():
                raise Paused
            after = await self._probe(ctx, with_notes=True, extra=text)
        if before is None or after is None:
            # 小テストができない(評価ケースが無い)キャラは、試さずに使わない
            return {"kind": kind, "adopted": False, "why": "小テストができない"}
        ok = notes.adopt(kind, before, after)
        self.notes.add(
            character_id=ctx.run.character_id,
            kind=kind,
            text=text,
            reason=d["reason"],
            run_id=ctx.run.id,
            before=before.rate,
            after=after.rate,
            adopted=ok,
            now=now,
            days=self._cfg.note_days,
        )
        return {
            "kind": kind,
            "text": text,
            "adopted": ok,
            "before": before.rate,
            "after": after.rate,
        }

    def _note_lines(self, cid: str | None) -> list[str]:
        return self.notes.lines(cid, self._clock(), self._cfg.note_max_tokens)

    def note_block(self) -> str | None:
        """今のキャラの返事に入れる申し送りの欄(ChatService が人格の文のすぐ後ろに入れる)。"""
        if not self.settings.notes_enabled():
            return None
        pack = self._characters.active_pack()
        if pack is None:
            return None
        try:
            return notes.note_block(self._note_lines(pack.id))
        except Exception:
            log.exception("申し送りを読めませんでした(申し送りなしで返答します)")
            return None

    async def _step_lora(self, ctx: _Ctx) -> str:
        """5. 学習データの候補を貯める: よい返事と、書き直した返事。"""
        if not self.settings.lora_enabled():
            return "skipped"
        per = (ctx.run.stats.get("measure") or {}).get("per_reply") or {}
        problems = {k: v.get("problems", []) for k, v in per.items()}
        scores = {k: v for k, v in per.items() if "score" in v}
        replies = [r for r in ctx.digest.replies if not self.candidates.has_message(r.message_id)]
        feel = (ctx.digest.stats.get("feelings") or [{}])[0].get("kind", "")
        now = self._clock()
        made = {"good": 0, "rewrite": 0}
        for item in lora.pick_good(
            replies,
            problems,
            scores,
            min_score=self._cfg.lora_good_min_score,
            limit=self._cfg.lora_good_max,
        ):
            self.candidates.add(
                character_id=ctx.run.character_id, run_id=ctx.run.id, kind="good", item=item,
                reply=item.reply, rejected=None, score=scores[item.message_id]["score"],
                reason=scores[item.message_id].get("reason", ""), emotion=feel, now=now,
            )  # fmt: skip
            made["good"] += 1
        lines = self._note_lines(ctx.run.character_id)
        targets = lora.pick_rewrite(
            replies,
            problems,
            scores,
            low=self._cfg.judge_low_score,
            limit=self._cfg.lora_rewrite_max,
        )
        async with self._memory.lock:
            for item in targets:
                if self._chat.is_generating():
                    raise Paused
                why = _why(problems.get(item.message_id, []), scores.get(item.message_id), item)
                fixed = await lora.rewrite(
                    self._llm, ctx.pack.model, ctx.persona, lines, item, why, ctx.rules,
                    self._cfg.llm_timeout_sec,
                )  # fmt: skip
                if fixed is None:
                    continue
                self.candidates.add(
                    character_id=ctx.run.character_id, run_id=ctx.run.id, kind="rewrite",
                    item=item, reply=fixed, rejected=item.reply,
                    score=(scores.get(item.message_id) or {}).get("score"), reason=why,
                    emotion=feel, now=now,
                )  # fmt: skip
                made["rewrite"] += 1
        ctx.run.stats["lora"] = made
        return "done"

    async def _step_diary(self, ctx: _Ctx) -> str:
        """6. 今日の振り返りを書く: エヴァの言葉で3行、自分の出来事として残す。"""
        d = ctx.digest
        if not d.replies and not d.episodes:
            return "skipped"  # 話していない日は書かない
        cue = diary.build_cue(
            ctx.day,
            [e["summary"] for e in d.episodes],
            d.stats,
            self._note_lines(ctx.run.character_id),
        )
        messages = []
        if ctx.persona is not None:
            messages.append({"role": "system", "content": ctx.persona})
        messages.append({"role": "user", "content": cue})
        async with self._memory.lock:
            try:
                text = await llm_calls.ask_json(
                    self._llm, messages, ctx.pack.model, self._cfg.llm_timeout_sec
                )
                got = diary.parse(text, self._cfg.diary_max_chars)
            except (TimeoutError, diary.DiaryError) as e:
                log.info("今日の振り返りを書けませんでした(%s)", e)
                return "failed"
        start = d.replies[0].created_at if d.replies else ctx.run.covered_from or ctx.run.covered_to
        saved = await asyncio.to_thread(
            diary.save,
            self._store.path,
            character_id=ctx.pack.id,
            day=ctx.day,
            diary=got,
            started_at=start,
            ended_at=ctx.run.covered_to,
            episode_ids=[e["id"] for e in d.episodes],
            model=ctx.pack.model,
            now=to_iso(self._clock()),
        )
        ctx.run.stats["diary"] = {"text": got.text, "insight": got.insight, **saved}
        return "done"

    _STEP_FUNCS: dict[str, Callable[[ReflectionService, _Ctx], Awaitable[str]]] = {
        "read": _step_read,
        "memory": _step_memory,
        "measure": _step_measure,
        "fix": _step_fix,
        "lora": _step_lora,
        "diary": _step_diary,
    }
    assert tuple(_STEP_FUNCS) == STEPS

    # --- 画面へ ---

    async def _publish(self, run: Run, status: str, step: str | None = None) -> None:
        if self._hub is None:
            return
        await self._hub.publish(
            {"type": "reflection", "status": status, "run_id": run.id, "day": run.day, "step": step}
        )

    def status(self) -> dict[str, Any]:
        """画面に出す今の様子。"""
        pack = self._characters.active_pack()
        cid = pack.id if pack else None
        now = self._clock()
        return {
            "running": self.running,
            "step": self._current_step,
            "due": None if self.running else self.due(now),
            "night": is_night(now, self._bed, self._wake),
            "character_id": cid,
            "unfinished": (u.to_json() if (u := self.runs.unfinished(cid)) else None),
            "notes": self._note_lines(cid) if cid else [],
            "candidates": self.candidates.counts(),
        }

    def morning_note(self) -> str | None:
        """翌朝の「一日のはじめ」の声かけに渡す、昨夜の振り返りの文(1回だけ触れてよい)。"""
        pack = self._characters.active_pack()
        if pack is None:
            return None
        since = to_iso(self._clock() - timedelta(hours=18))
        return diary.last_diary(self._store.path, pack.id, since)


def _why(kinds: list[str], score: dict[str, Any] | None, item: Any) -> str:
    """書き直しの理由(LLM に見せる直したい点)。"""
    words = {
        "call_name": "マスターの呼び方の回数が多い",
        "too_long": "長すぎる",
        "first_person": "一人称が違う",
        "politeness": "丁寧語になっていない文がある",
        "emoji": "絵文字を使っている",
        "forbidden": "使わない言い回しや書式を使っている",
    }
    parts = [words[k] for k in dict.fromkeys(kinds) if k in words]
    if score and score.get("reason") and int(score.get("score", 5)) <= 3:
        parts.append(str(score["reason"]))
    if getattr(item, "corrected", False):
        parts.append("直後にマスターから訂正された")
    return "、".join(parts) or "設定から少し外れている"
