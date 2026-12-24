"""記憶の整理係(記憶のグラフ 段階5「自分で整理する」。設計書 §6「夜の整理」)。

長く話しかけられていないとき(既定60分)に、1日1回くらい動き、記憶を見直して「提案」を作る。
- 重複: 同じことを言っている事実の組、同じ人・ものの組 → まとめる提案
- 食い違い: 両立しない事実の組(「コーヒーが好き」と「コーヒーが苦手」)→ どちらを残すかの提案

提案はマスターが記憶の窓の「確認待ち」で決める(承認・却下・保留)。整理係は自分では記憶を
書き換えない(名寄せや食い違いを間違えると、別人が混ざったり正しい記憶が消えたりするため。
設計書 §6 の課題)。承認したときの書き換えは memory/graph/(グラフの係)が行い、取り消せる。

GPU を使うので、記憶づくりと同じく、話しかけられたら止まる。LLM に聞いた組は、答えが
「何もなし」でも記録し、同じ組を二度と聞かない(記憶ごとに一度だけ、の考えは段階3の推測と同じ)。

段階5の後半で足した仕事(1回の整理で、この順に行う):
1. しまい込み(LLM なし・自動): 期限を過ぎた予定・約束と、重要度が低く長く使っていない記憶を
   「しまう」。しまった記憶を返答に使ったら戻す。軽い変更なので提案にしない(設計書 §6。
   変更の記録に「整理係」として残り、まとめて取り消せる)
2. 弱い推測の見直し(LLM なし・提案): 確かさが低く、長く一度も思い出しに使われていない
   AI の推測の関係を「合っている / 違う / そのまま」の提案にする
3. 話題のまとまり(NetworkX + LLM の名前): topics.py。グラフの色分けに使う
4. 重複・食い違いの組を LLM に確かめる(前半)
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sentinel_core.db import json_str_list, now_iso
from sentinel_core.llm.client import LLMClient, LLMUnavailableError
from sentinel_core.llm.json_reply import json_object
from sentinel_core.memory import graph, topics
from sentinel_core.memory.inferrer import KIND_NAME
from sentinel_core.memory.longterm import LongTermStore

log = logging.getLogger("sentinel.memory")

# 1回の LLM 呼び出しで見せる組の数(多すぎると小さなモデルが取りこぼす。推測と同じ)
PAIRS_PER_CALL = 12
# 理由の文の長さの上限
MAX_REASON_CHARS = 100
# 事実の分類の画面の名前(LLM に見せる。どちらが新しい話かを判断しやすくする)
CATEGORY_NAME = {
    "profile": "プロフィール",
    "preference": "好み",
    "plan": "予定",
    "promise": "約束",
    "work": "仕事・学業",
    "health": "体調",
    "relationship": "人間関係",
    "habit": "習慣",
    "other": "その他",
}

ORGANIZER_SYSTEM = """あなたは記憶の整理係です。キャラクターは演じません。
記憶の組のそれぞれについて、次のどれに当たるかを判断し、JSON だけで答えてください。

- same: 同じことを言っている(言い方が違うだけ)。人・ものの組なら、同じ人・同じもの
- conflict: 両立しない(どちらかが古い、または間違っている)。事実の組のときだけ
- none: どちらでもない。話題が近くても、別のことを言っているなら none

決まり:
- 迷ったら none にする(間違ってまとめると、正しい記憶が消えるため)
- 「好き」と「とても好き」のように、片方が詳しいだけなら same
- same と conflict のときは、残す方を keep に "A" か "B" で書く。
  新しい情報(日付が後)・詳しい方・正しそうな方を残す
- reason は、なぜそう言えるかを1文で

出力の形:
{"results": [{"pair": 1, "verdict": "same", "keep": "B", "reason": "..."}]}
どの組も none なら {"results": []}
"""


@dataclass
class Candidate:
    """LLM に見せる組。a_id < b_id にそろえる(同じ組を二度聞かないための鍵)。"""

    item_type: str  # fact / entity
    a_id: str
    a_text: str
    b_id: str
    b_text: str
    label: str  # 組の種類の説明(「事実・好み」「人物」など)
    distance: float | None


@dataclass
class Verdict:
    kind: str  # merge / conflict
    keep_id: str
    reason: str


class OrganizeError(ValueError):
    """LLM の出力から判断を読み取れなかった。"""


def build_messages(cands: Sequence[Candidate]) -> list[dict[str, str]]:
    lines = []
    for i, p in enumerate(cands, start=1):
        lines.append(f"[{i}] ({p.label})\n    A: {p.a_text}\n    B: {p.b_text}")
    user = "## 記憶の組\n" + "\n".join(lines)
    return [{"role": "system", "content": ORGANIZER_SYSTEM}, {"role": "user", "content": user}]


async def judge(
    llm: LLMClient, cands: Sequence[Candidate], model: str | None
) -> dict[int, Verdict]:
    """組を LLM に見せ、重複・食い違いを判断させる。{組の番号(0から): 判断}。"""
    if not cands:
        return {}
    messages = build_messages(cands)
    complete_json = getattr(llm, "complete_json", None)
    if complete_json is not None:
        text = await complete_json(messages, model=model)
    else:
        text = "".join([d async for d in llm.stream_chat(messages, model=model)])
    return parse(text, cands)


def parse(text: str, cands: Sequence[Candidate]) -> dict[int, Verdict]:
    """LLM の出力を読む。使えない項目(知らない判断・範囲外の番号・ものの食い違い)は捨てる。"""
    data = json_object(text, OrganizeError)
    items = data.get("results") if isinstance(data, dict) else None
    out: dict[int, Verdict] = {}
    for x in items if isinstance(items, list) else []:
        if not isinstance(x, dict):
            continue
        n = x.get("pair")
        verdict = x.get("verdict")
        if not isinstance(n, int) or not 1 <= n <= len(cands) or n - 1 in out:
            continue
        c = cands[n - 1]
        if verdict == "same":
            kind = "merge"
        elif verdict == "conflict" and c.item_type == "fact":
            kind = "conflict"  # 人・ものの「食い違い」は意味を持たないので捨てる
        else:
            continue
        keep = c.b_id if x.get("keep") == "B" else c.a_id
        reason = str(x.get("reason") or "").strip()[:MAX_REASON_CHARS] or "AI の判断"
        out[n - 1] = Verdict(kind, keep, reason)
    return out


class Organizer:
    def __init__(
        self,
        db_path: Path,
        longterm: LongTermStore,
        llm: LLMClient,
        *,
        lock: asyncio.Lock,
        embed_model: Callable[[], str | None],
        chat_model: Callable[[], str | None] = lambda: None,
        default_model: str = "",
        is_busy: Callable[[], bool] = lambda: False,
        enabled: bool = True,
        idle_seconds: float = 3600,
        interval_hours: float = 20,
        max_pairs: int = 40,
        fact_max_distance: float = 0.3,
        entity_max_distance: float = 0.25,
        archive_enabled: bool = True,
        archive_unused_days: float = 365,
        archive_max_importance: float = 0.3,
        weak_edge_confidence: float = 0.5,
        weak_edge_days: float = 30,
        weak_edge_max: int = 10,
        topics_enabled: bool = True,
        topic_min_size: int = 4,
        topic_max: int = 12,
    ) -> None:
        self._path = db_path
        self._lt = longterm
        self._llm = llm
        # 記憶づくりと同じ鍵。GPU を使う仕事は同時に1つだけ
        self._lock = lock
        # 候補探しに使う埋め込みモデルの名前(None なら埋め込みが無いので、事実の候補は探さない)
        self._embed_model = embed_model
        self._chat_model = chat_model
        self._default_model = default_model
        self._is_busy = is_busy
        self._enabled = enabled
        # この秒数だけ話しかけられなければ動く(既定60分。記憶づくりの15分より長く、
        # 「しばらく使っていない」ときだけにする)
        self._idle_seconds = idle_seconds
        # 前に最後まで動いてから、これだけ時間が空いていなければ動かない(1日1回くらい)
        self._interval = timedelta(hours=interval_hours)
        # 1回で LLM に見せる組の数の上限(残りは次の回)
        self._max_pairs = max_pairs
        # 候補にする組の、埋め込みの距離の上限(事実どうし・ものどうし)
        self._fact_max_distance = fact_max_distance
        self._entity_max_distance = entity_max_distance
        # しまい込み: 重要度が archive_max_importance より低く、archive_unused_days 日のあいだ
        # 話にも思い出しにも出てこない記憶(と、期限を過ぎた予定・約束)
        self._archive_enabled = archive_enabled
        self._archive_unused = timedelta(days=archive_unused_days)
        self._archive_max_importance = archive_max_importance
        # 弱い推測の見直し: 確かさが weak_edge_confidence より低く、weak_edge_days 日たっても
        # 一度も思い出しに使われていない推測の関係。1回で weak_edge_max 件まで
        self._weak_confidence = weak_edge_confidence
        self._weak_age = timedelta(days=weak_edge_days)
        self._weak_max = weak_edge_max
        # 話題のまとまり: topic_min_size 個以上の点のまとまりを、大きい順に topic_max 個まで
        self._topics_enabled = topics_enabled
        self._topic_min_size = topic_min_size
        self._topic_max = topic_max
        self._graph = graph.MemoryGraph(db_path)
        self._timer: asyncio.Task[None] | None = None
        self._job: asyncio.Task[dict[str, int]] | None = None
        self._counts: dict[str, int] = _zero()
        # 自動の整理を夜の振り返りに任せるか。attach_night でつなぐ
        self._night_only: Callable[[], bool] = lambda: False

    def attach_night(self, night_only: Callable[[], bool]) -> None:
        """自動の整理を夜に任せるかを、その都度聞く先をつなぐ。"""
        self._night_only = night_only

    # --- 合図(MemoryScheduler から転送される) ---
    def start(self) -> None:
        """起動時。しばらく話しかけられなければ動く。"""
        self._restart_timer()

    def on_user_activity(self) -> None:
        """話しかけられた。動いている整理を止め、待ち時間を数え直す。"""
        self._cancel_timer()
        if self._job and not self._job.done():
            self._job.cancel()  # GPU を会話に譲る。済んだ組の結果は保存してある

    def on_turn_finished(self) -> None:
        self._restart_timer()

    async def aclose(self) -> None:
        self._cancel_timer()
        if self._job and not self._job.done():
            self._job.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._job

    @property
    def running(self) -> bool:
        return self._job is not None and not self._job.done()

    # --- 本体 ---
    def due(self) -> bool:
        """前に最後まで動いてから interval_hours たったか(一度も動いていなければ True)。"""
        with graph.connect(self._path) as c:
            row = c.execute(
                "SELECT MAX(finished_at) FROM mem_organize_runs WHERE status='done'"
            ).fetchone()
        if not row or not row[0]:
            return True
        last = datetime.strptime(str(row[0]), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        return datetime.now(UTC) - last >= self._interval

    def done_since(self, stamp: str) -> bool:
        """stamp(UTC の時刻)より後に、最後まで整理したことがあるか。

        夜の振り返りが「今日はもう整理したか」を見るのに使う。前回からの時間(due)で見ると、
        昨夜遅くに動いた次の夜は「まだ20時間たっていない」となり、1晩おきになってしまう。
        """
        with graph.connect(self._path) as c:
            row = c.execute(
                "SELECT 1 FROM mem_organize_runs WHERE status='done' AND finished_at>=? LIMIT 1",
                (stamp,),
            ).fetchone()
        return row is not None

    async def run(self, trigger: str = "manual") -> dict[str, Any]:
        """整理を1回動かす。trigger が idle / rest なら、前回から時間が空いていないときは動かない。

        idle = 無操作が organize_idle_minutes 続いた。rest = エヴァが休んでいる
        (脳波モードが δ/θ。emotion/ticker.py)。どちらも「勝手に動く」ので同じ扱いにする。

        戻り値: {"status": done|cancelled|failed|skipped, "counts": {...}}
        """
        automatic = trigger in ("idle", "rest")
        # night = 夜の振り返りから。いつ動くかは振り返りの側が決めるので、間隔は見ない
        if not self._enabled and (automatic or trigger == "night"):
            return {"status": "skipped", "reason": "disabled"}
        if automatic and self._night_only():
            return {"status": "skipped", "reason": "night"}  # 夜の振り返りがまとめて行う
        if self._is_busy():
            return {"status": "skipped", "reason": "busy"}
        if automatic and not self.due():
            return {"status": "skipped", "reason": "not_due"}
        async with self._lock:
            model = self._chat_model()
            run_id = self._start_run(trigger, model or self._default_model)
            self._counts = _zero()
            self._job = asyncio.get_running_loop().create_task(self._organize(run_id, model))
            try:
                counts = await self._job
                self._finish_run(run_id, "done", counts)
                return {"status": "done", "counts": counts}
            except asyncio.CancelledError:
                self._finish_run(run_id, "cancelled", self._counts)
                current = asyncio.current_task()
                if current is not None and current.cancelling():
                    raise
                return {"status": "cancelled", "counts": self._counts}
            except LLMUnavailableError as e:
                self._finish_run(run_id, "failed", self._counts, str(e))
                log.warning("記憶の整理を中断しました(推論サーバーに接続できません): %s", e)
                return {"status": "failed", "counts": self._counts, "error": str(e)}
            finally:
                self._job = None

    async def _organize(self, run_id: str, model: str | None) -> dict[str, int]:
        # LLM に聞かない段(しまい込み・弱い推測の見直し・候補探し)は、記憶が増えるほど重くなる。
        # 特に候補探しは全部の組の距離を測るので、事実 3,000 件で 20 秒を超える
        # (scripts/bench_memory.py)。
        # イベントループの上で動かすと返事や声が止まるので、別のスレッドで動かす(健康診断 H1)。
        # DB の接続は呼び出しごとに開くので、スレッドをまたいでも安全
        if self._archive_enabled:
            await asyncio.to_thread(self._archive)
        await asyncio.to_thread(self._weak_edges, run_id)
        if self._topics_enabled:
            await self._topics(run_id, model)
        cands = await asyncio.to_thread(self.candidates)
        for i in range(0, len(cands), PAIRS_PER_CALL):
            if self._is_busy():
                raise asyncio.CancelledError  # チャットが始まった。残りは次の回
            chunk = cands[i : i + PAIRS_PER_CALL]
            try:
                verdicts = await judge(self._llm, chunk, model)
            except OrganizeError as e:
                # 壊れた答えが続くと同じ組で GPU を使い続けるので、聞いたことにして先へ進む
                log.warning("記憶の整理の答えを読めませんでした: %s", e)
                verdicts = {}
            self._save(run_id, model or self._default_model, chunk, verdicts)
        n = self._counts
        if n["merge"] or n["conflict"] or n["archived"] or n["weak_edges"] or n["topics"]:
            log.info(
                "記憶を整理しました(重複 %d・食い違い %d・見直し %d の提案、しまった %d、"
                "戻した %d、話題 %d)",
                n["merge"],
                n["conflict"],
                n["weak_edges"],
                n["archived"],
                n["restored"],
                n["topics"],
            )
        return dict(self._counts)

    # --- 1. しまい込み ---
    def _archive(self) -> None:
        """使ったしまった記憶を戻し、古い記憶をしまう(どちらも変更の記録に残り、取り消せる)。"""
        _, restored = self._graph.restore_used("整理係: しまっていた記憶を返答に使ったので戻した")
        self._counts["restored"] = restored
        items = self.archive_candidates()
        if items:
            expired = sum(1 for _, _, why in items if why == "expired")
            self._graph.archive(
                [(t, i) for t, i, _ in items],
                f"整理係: 古い記憶をしまった(期限切れ {expired}・長く使っていない "
                f"{len(items) - expired})",
            )
        self._counts["archived"] = len(items)

    def archive_candidates(self, now: datetime | None = None) -> list[tuple[str, str, str]]:
        """しまう記憶 (種類, ID, 理由 expired|unused)。

        - expired: 期限(expires_at)が今日より前の予定・約束(思い出しでもすでに使っていない)
        - unused: 重要度が低く、作った・再確認した日から archive_unused_days 日たち、その間に
          一度も返答に使われていない(参照履歴に無い)事実・出来事
        固定した事実と、マスターが確かめた記憶はしまわない(大事だと分かっているため)。
        その期間にマスターが画面で触った記憶(直した・戻した・しまうのを取り消した)もしまわない
        (取り消した次の回に、またしまうと、取り消した意味が無くなる)。
        """
        now = now or datetime.now(UTC)
        today = now.astimezone().date().isoformat()
        cutoff = (now - self._archive_unused).strftime("%Y-%m-%dT%H:%M:%SZ")
        # その日より後に、返答に使ったか(参照履歴)
        used = (
            "EXISTS (SELECT 1 FROM recall_traces r JOIN turn_logs t ON t.id=r.turn_id "
            "WHERE r.item_id=x.id AND t.started_at >= :cutoff)"
        )
        touched = (
            "EXISTS (SELECT 1 FROM mem_revisions v WHERE v.item_id=x.id AND v.actor='master' "
            "AND v.created_at >= :cutoff)"
        )
        args = {"today": today, "cutoff": cutoff, "imp": self._archive_max_importance}
        out: list[tuple[str, str, str]] = []
        with graph.connect(self._path) as c:
            for r in c.execute(
                "SELECT x.id, CASE WHEN x.expires_at IS NOT NULL AND x.expires_at < :today "
                "THEN 'expired' ELSE 'unused' END AS why FROM facts x "
                "JOIN mem_nodes n ON n.id=x.id "
                "WHERE x.status='active' AND x.archived_at IS NULL AND x.pinned=0 "
                f"AND n.origin<>'confirmed' AND NOT {touched} AND ("
                " (x.expires_at IS NOT NULL AND x.expires_at < :today) OR "
                f" (x.importance < :imp AND x.updated_at < :cutoff AND NOT {used}))",
                args,
            ):
                out.append(("fact", r["id"], r["why"]))
            for r in c.execute(
                "SELECT x.id FROM episodes x JOIN mem_nodes n ON n.id=x.id "
                "WHERE x.status='active' AND x.archived_at IS NULL AND n.origin<>'confirmed' "
                f"AND NOT {touched} AND x.importance < :imp AND x.ended_at < :cutoff "
                f"AND NOT {used}",
                args,
            ):
                out.append(("episode", r["id"], "unused"))
        return out

    # --- 2. 弱い推測の見直し ---
    def _weak_edges(self, run_id: str, now: datetime | None = None) -> None:
        """弱く、使われていない推測の関係を、見直しの提案にする(一度提案した線は二度と出さない)。"""
        if self._weak_max <= 0:
            return
        now = now or datetime.now(UTC)
        cutoff = (now - self._weak_age).strftime("%Y-%m-%dT%H:%M:%SZ")
        stamp = now_iso()
        with graph.connect(self._path) as c:
            used: set[str] = set()
            for r in c.execute("SELECT edge_ids FROM recall_traces WHERE edge_ids<>'[]'"):
                used.update(json_str_list(r[0]))
            rows = c.execute(
                "SELECT e.id, e.confidence, e.created_at FROM mem_edges e "
                "JOIN mem_nodes s ON s.id=e.src JOIN mem_nodes d ON d.id=e.dst "
                "WHERE e.origin='inferred' AND e.status='active' AND e.confidence < ? "
                "AND e.created_at < ? AND s.status='active' AND d.status='active' "
                "AND NOT EXISTS (SELECT 1 FROM mem_proposals p "
                "                WHERE p.item_type='edge' AND p.a_id=e.id) "
                "ORDER BY e.confidence, e.created_at",
                (self._weak_confidence, cutoff),
            ).fetchall()
            for r in rows:
                if r["id"] in used:
                    continue  # 一度でも思い出しに使った関係は、役に立っている
                if self._counts["weak_edges"] >= self._weak_max:
                    break
                days = int(
                    (
                        now
                        - datetime.strptime(r["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
                            tzinfo=UTC
                        )
                    ).days
                )
                c.execute(
                    "INSERT OR IGNORE INTO mem_proposals(id,kind,item_type,a_id,b_id,status,"
                    "reason,run_id,created_at) VALUES(?,'weak_edge','edge',?,'','pending',?,?,?)",
                    (
                        graph.new_id(),
                        r["id"],
                        f"AI の推測(確かさ {float(r['confidence']):.2f})のまま、{days}日のあいだ"
                        "一度も思い出しに使われていません",
                        run_id,
                        stamp,
                    ),
                )
                self._counts["weak_edges"] += 1

    # --- 3. 話題のまとまり ---
    async def _topics(self, run_id: str, model: str | None) -> None:
        """まとまりを見つけ、新しいまとまりにだけ LLM が名前を付けて、全部入れ替える。

        話しかけられて止まったときは保存しない(前回のまとまりのまま。次の回で作り直す)。
        """
        try:
            # まとまり探し(Louvain 法)も全部の点と線を読むので、別のスレッドで
            groups = await asyncio.to_thread(self._find_groups)
        except ImportError:
            log.warning("NetworkX が無いので、話題のまとまりは作りません")
            return
        new = [g for g in groups if g.reuse is None]
        for i in range(0, len(new), topics.TOPICS_PER_CALL):
            if self._is_busy():
                raise asyncio.CancelledError
            chunk = new[i : i + topics.TOPICS_PER_CALL]
            try:
                names = await topics.name_groups(self._llm, chunk, model)
            except topics.TopicError as e:
                log.warning("話題の名前の答えを読めませんでした: %s", e)
                names = {}
            for j, g in enumerate(chunk):
                if j in names:
                    g.name = names[j]
        with graph.connect(self._path) as c:
            for g in new:
                if g.name is None:
                    g.name, g.named_by = topics.fallback_name(c, g), "fallback"
            self._counts["topics"] = topics.save(c, groups, run_id, model or self._default_model)

    def _find_groups(self) -> list[topics.Group]:
        """まとまりを見つけ、前回の話題と突き合わせる(別のスレッドから呼ぶ。読むだけ)。"""
        with graph.connect(self._path) as c:
            groups = topics.find_groups(c, self._topic_min_size, self._topic_max)
            topics.match_previous(c, groups)
        return groups

    def candidates(self) -> list[Candidate]:
        """LLM に見せる組。まだ聞いていない組を、近い順に max_pairs 件まで。

        - 事実どうし: 埋め込みの距離が fact_max_distance 以下(意味が近い = 重複か食い違いの候補)
        - ものどうし: 同じ種類で、名前の片方がもう片方を含む(「田中」と「田中課長」)か、
          埋め込みの距離が entity_max_distance 以下
        """
        model = self._embed_model()
        with graph.connect(self._path) as c:
            asked = {(r[0], r[1]) for r in c.execute("SELECT a_id, b_id FROM mem_proposals")}
        pairs: dict[tuple[str, str], tuple[str, float | None]] = {}
        if model:
            for a, b, d in self._lt.close_pairs(
                model, ["fact"], max_distance=self._fact_max_distance
            ):
                pairs.setdefault((a, b), ("fact", d))
            for a, b, d in self._lt.close_pairs(
                model, graph.ENTITY_KINDS, max_distance=self._entity_max_distance, same_kind=True
            ):
                pairs.setdefault((a, b), ("entity", d))
        for a, b in self._name_pairs():
            pairs.setdefault((a, b), ("entity", None))
        todo = [(k, v) for k, v in pairs.items() if k not in asked]
        # 近い組から(名前だけで見つけた組は、距離が分からないので後ろ)
        todo.sort(key=lambda kv: 9.0 if kv[1][1] is None else kv[1][1])
        out: list[Candidate] = []
        with graph.connect(self._path) as c:
            for (a, b), (item_type, dist) in todo[: self._max_pairs]:
                if graph.has_edge(c, a, b, "supersedes"):
                    continue  # 版の置き換えでつながっている組は、もう整理済み
                ta, la = _describe(c, item_type, a)
                tb, lb = _describe(c, item_type, b)
                # 分類が違う事実の組は、分類を書かない(片方の分類だけだと誤解させる)
                label = la if la == lb else "事実"
                out.append(Candidate(item_type, a, ta, b, tb, label, dist))
        return out

    def _name_pairs(self) -> list[tuple[str, str]]:
        """名前(別名も)の片方がもう片方を含む、同じ種類のものの組。"""
        with graph.connect(self._path) as c:
            rows = c.execute(
                "SELECT id, kind, label FROM mem_nodes WHERE status='active' "
                f"AND kind IN ({','.join('?' * len(graph.ENTITY_KINDS))})",
                graph.ENTITY_KINDS,
            ).fetchall()
            keys = {
                r["id"]: (
                    r["kind"],
                    set().union(
                        *(
                            graph.name_keys(n, r["kind"])
                            for n in [r["label"], *graph.aliases_of(c, r["id"])]
                        )
                    ),
                )
                for r in rows
            }
        out: list[tuple[str, str]] = []
        ids = sorted(keys)
        for i, a in enumerate(ids):
            ka_kind, ka = keys[a]
            for b in ids[i + 1 :]:
                kb_kind, kb = keys[b]
                if ka_kind != kb_kind:
                    continue
                # 2文字以上の名前が、もう片方の名前に含まれる(1文字だと何にでも含まれる)
                if any(len(x) >= 2 and len(y) >= 2 and (x in y or y in x) for x in ka for y in kb):
                    out.append((a, b))
        return out

    def _save(
        self,
        run_id: str,
        model: str,
        chunk: Sequence[Candidate],
        verdicts: dict[int, Verdict],
    ) -> None:
        """聞いた組を全部記録する(提案になったものは pending、何もなしは clear)。"""
        now = now_iso()
        with graph.connect(self._path) as c:
            for i, cand in enumerate(chunk):
                v = verdicts.get(i)
                c.execute(
                    "INSERT OR IGNORE INTO mem_proposals(id,kind,item_type,a_id,b_id,status,"
                    "keep_id,reason,distance,model,run_id,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        graph.new_id(),
                        v.kind if v else "none",
                        cand.item_type,
                        cand.a_id,
                        cand.b_id,
                        "pending" if v else "clear",
                        v.keep_id if v else None,
                        v.reason if v else None,
                        cand.distance,
                        model,
                        run_id,
                        now,
                    ),
                )
                self._counts["pairs"] += 1
                if v:
                    self._counts[v.kind] += 1

    # --- 動かした記録 ---
    def _start_run(self, trigger: str, model: str) -> str:
        rid = graph.new_id()
        with graph.connect(self._path) as c:
            c.execute(
                "INSERT INTO mem_organize_runs(id,started_at,status,trigger,model) "
                "VALUES(?,?,'running',?,?)",
                (rid, now_iso(), trigger, model),
            )
        return rid

    def _finish_run(
        self, run_id: str, status: str, counts: dict[str, int], error: str | None = None
    ) -> None:
        with graph.connect(self._path) as c:
            c.execute(
                "UPDATE mem_organize_runs SET finished_at=?, status=?, counts=?, error=? "
                "WHERE id=?",
                (now_iso(), status, json.dumps(counts), error, run_id),
            )

    def runs(self, limit: int = 10) -> list[dict[str, Any]]:
        """最近の整理の記録(新しい順)。"""
        with graph.connect(self._path) as c:
            rows = [
                dict(r)
                for r in c.execute(
                    "SELECT * FROM mem_organize_runs ORDER BY started_at DESC, rowid DESC LIMIT ?",
                    (limit,),
                )
            ]
        for r in rows:
            r["counts"] = json.loads(r["counts"] or "{}")
        return rows

    # --- タイマー ---
    def _restart_timer(self) -> None:
        self._cancel_timer()
        if self._enabled and self._idle_seconds >= 0:
            self._timer = asyncio.get_running_loop().create_task(self._fire_after())

    def _cancel_timer(self) -> None:
        if self._timer and not self._timer.done():
            self._timer.cancel()
        self._timer = None

    async def _fire_after(self) -> None:
        await asyncio.sleep(self._idle_seconds)
        try:
            await self.run("idle")
        except Exception:  # 整理の失敗で、コア全体を落とさない
            log.exception("記憶の整理で予期しないエラー")


def _zero() -> dict[str, int]:
    """1回の整理の件数。pairs = LLM に聞いた組、merge = 重複の提案、conflict = 食い違いの提案、
    archived = しまった記憶、restored = 戻した記憶、weak_edges = 見直しの提案、topics = 話題の数。
    """
    return {
        "pairs": 0,
        "merge": 0,
        "conflict": 0,
        "archived": 0,
        "restored": 0,
        "weak_edges": 0,
        "topics": 0,
    }


def _describe(c: Any, item_type: str, item_id: str) -> tuple[str, str]:
    """LLM に見せる文と、組の種類の説明。事実には覚えた日を付ける(どちらが新しいかの手がかり)。"""
    if item_type == "fact":
        row = c.execute(
            "SELECT content, category, created_at FROM facts WHERE id=?", (item_id,)
        ).fetchone()
        day = str(row["created_at"] or "")[:10]
        cat = CATEGORY_NAME.get(row["category"], row["category"])
        return f"{row['content']}(覚えた日 {day})", f"事実・{cat}"
    row = c.execute("SELECT kind, label FROM mem_nodes WHERE id=?", (item_id,)).fetchone()
    aliases = graph.aliases_of(c, item_id)
    text = row["label"] + (f"(別名: {'、'.join(aliases)})" if aliases else "")
    return text, KIND_NAME.get(row["kind"], row["kind"])
