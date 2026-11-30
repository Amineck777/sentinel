"""疑似感情の係(ADR 0118)。体の層の保存と読み出しを1か所に集める。

計算は body.py(DB に触らない)に任せ、ここは「DB から状態を読む → 計算 → 保存」だけを行う。
記憶のグラフの係(memory/graph/)と同じく、疑似感情の表(affect_*)に書くのはこのクラスだけにする。

- on_activity: 発言を見ずに「起きている」ことだけ記録する(on_turn と同じ)
- on_turn:     マスターの発言(と時刻)から気持ちを生み、ホルモンを出す。睡眠圧も確定させる
- on_reply:    エヴァが返答に書いた感情タグを、弱い気持ちとして残す
- inner_state: 内面メモ(プロンプトに入れる文)と、観測ログ用の要約
- pulse:       ホルモンを手で上げ下げする(確認用 API から)
- snapshot:    今の体の状態と気持ちを返す。読むときに経過時間から計算する
- history / undo / redo / reset: 記憶の窓の「気持ち」タブ(PR6)。線・履歴・判定の取り消し・初期化

キャラごとに状態を持つ。汎用モード(キャラなし)では何もしない(ADR 0118 §1)。
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sentinel_core.emotion import allostasis, body, feelings, memo, relationship, rules, waves
from sentinel_core.emotion.body import BodyParams, BodyState, Pulse, SleepState
from sentinel_core.emotion.feelings import Feeling
from sentinel_core.emotion.judge import BreakAffect
from sentinel_core.emotion.rules import Appraisal, Context

log = logging.getLogger("sentinel.affect")

# DB に入れる時刻の形(memory/store.py の now_iso と同じ。UTC・秒精度)
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def to_iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime(_TIME_FORMAT)


def from_iso(text: str) -> datetime:
    return datetime.strptime(text, _TIME_FORMAT).replace(tzinfo=UTC)


def utcnow() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


class AffectEngine:
    def __init__(
        self,
        db_path: Path,
        params_for: Callable[[str], BodyParams | None],
        *,
        enabled: bool = True,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        """params_for: キャラ ID からそのキャラの体の性質を返す(Pack が無ければ None)。
        clock: 今の時刻(テストで時間を進めるために差し替えられる)。"""
        self._path = db_path
        self._params_for = params_for
        self._enabled = enabled
        self._clock = clock

    @property
    def enabled(self) -> bool:
        return self._enabled

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        # with 1回 = 1トランザクション。抜けるときに確定(例外なら取り消し)して閉じる
        with closing(sqlite3.connect(self._path)) as c:
            c.row_factory = sqlite3.Row
            with c:
                yield c

    def _params(self, character_id: str | None) -> BodyParams | None:
        if not self._enabled or not character_id:
            return None  # 汎用モード・無効なら体の層を持たない
        return self._params_for(character_id)

    # --- 状態の読み書き ---

    def _load(self, c: sqlite3.Connection, character_id: str) -> BodyState:
        row = c.execute(
            "SELECT sleep_pressure, sleep_at, drift FROM affect_state WHERE character_id = ?",
            (character_id,),
        ).fetchone()
        sleep = None
        if row and row["sleep_at"]:
            sleep = SleepState(pressure=float(row["sleep_pressure"]), at=from_iso(row["sleep_at"]))
        pulses = [
            Pulse(
                at=from_iso(r["at"]),
                hormone=r["hormone"],
                amount=float(r["amount"]),
                half_life_min=float(r["half_life_min"]),
                source=r["source"],
                id=r["id"],
            )
            for r in c.execute(
                "SELECT * FROM affect_pulses WHERE character_id = ? AND status = 'active' "
                "ORDER BY at",
                (character_id,),
            )
        ]
        return BodyState(pulses=pulses, sleep=sleep)

    def _with_drift(self, c: sqlite3.Connection, character_id: str, p: BodyParams) -> BodyParams:
        """保存してある長期の揺らぎを性質に重ねる。

        - 親しさ: 高いほどオキシトシンの基準点が上がる(絆。PR4、relationship.py)
        - 長期の揺らぎ(アロスタシス、PR5): 保存した drift(コルチゾールの基準点のずれ)
        """
        row = c.execute(
            "SELECT drift, closeness FROM affect_state WHERE character_id = ?", (character_id,)
        ).fetchone()
        drift = (
            {k: float(v) for k, v in json.loads(row["drift"]).items()}
            if row and row["drift"]
            else {}
        )
        closeness = float(row["closeness"]) if row else relationship.CLOSENESS_INIT
        shift = relationship.oxytocin_shift(closeness)
        if shift:
            drift["oxytocin"] = drift.get("oxytocin", 0.0) + shift
        if not drift:
            return p
        return replace(p, drift=drift)

    def _relation(self, c: sqlite3.Connection, character_id: str) -> tuple[float, float]:
        """今の(信頼, 親しさ)。まだ記録が無ければ初期値。"""
        row = c.execute(
            "SELECT trust, closeness FROM affect_state WHERE character_id = ?", (character_id,)
        ).fetchone()
        if not row:
            return relationship.TRUST_INIT, relationship.CLOSENESS_INIT
        return float(row["trust"]), float(row["closeness"])

    def _day_start(self, now: datetime, p: BodyParams) -> datetime:
        """マスターの時間帯での、今日の 0 時(1日の上限を数える区切り)。"""
        local = now.astimezone(p.tz) if p.tz else now.astimezone()
        return local.replace(hour=0, minute=0, second=0, microsecond=0)

    def _change_relation(
        self,
        c: sqlite3.Connection,
        character_id: str,
        p: BodyParams,
        now: datetime,
        d_trust: float,
        d_closeness: float,
        *,
        reason: str,
        source: str,
        episode_id: str | None = None,
        message_id: str | None = None,
        milestone: str | None = None,
    ) -> dict[str, Any] | None:
        """信頼・親しさを動かし、履歴に1行残す。1回・1日の上限で縮める(relationship.py)。

        何も動かず節目も無ければ記録しない(None)。
        """
        since = to_iso(self._day_start(now, p))
        used = c.execute(
            "SELECT coalesce(sum(d_trust), 0) AS t, coalesce(sum(d_closeness), 0) AS k "
            "FROM relationship_events WHERE character_id = ? AND status = 'active' AND at >= ?",
            (character_id, since),
        ).fetchone()
        dt = relationship.capped(d_trust, float(used["t"]))
        dk = relationship.capped(d_closeness, float(used["k"]))
        trust, closeness = self._relation(c, character_id)
        new_t, new_k = relationship.apply(trust, dt), relationship.apply(closeness, dk)
        # 0〜1 の端で止まった分は、動かなかったことにする(履歴の合計と今の値を合わせるため)
        dt, dk = new_t - trust, new_k - closeness
        if abs(dt) < 1e-9 and abs(dk) < 1e-9 and not milestone:
            return None
        c.execute(
            "INSERT INTO affect_state(character_id, trust, closeness, updated_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(character_id) DO UPDATE SET "
            "trust = excluded.trust, closeness = excluded.closeness, "
            "updated_at = excluded.updated_at",
            (character_id, new_t, new_k, to_iso(now)),
        )
        eid = uuid.uuid4().hex
        c.execute(
            "INSERT INTO relationship_events(id, character_id, at, d_trust, d_closeness, "
            "trust_after, closeness_after, reason, source, episode_id, message_id, milestone) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                eid,
                character_id,
                to_iso(now),
                dt,
                dk,
                new_t,
                new_k,
                reason,
                source,
                episode_id,
                message_id,
                milestone,
            ),
        )
        return {
            "id": eid,
            "d_trust": round(dt, 4),
            "d_closeness": round(dk, 4),
            "trust": round(new_t, 4),
            "closeness": round(new_k, 4),
            "reason": reason,
            "milestone": milestone,
        }

    def _save_sleep(
        self, c: sqlite3.Connection, character_id: str, sleep: SleepState, now: datetime
    ) -> None:
        c.execute(
            "INSERT INTO affect_state(character_id, sleep_pressure, sleep_at, updated_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(character_id) DO UPDATE SET "
            "sleep_pressure = excluded.sleep_pressure, sleep_at = excluded.sleep_at, "
            "updated_at = excluded.updated_at",
            (character_id, sleep.pressure, to_iso(sleep.at), to_iso(now)),
        )

    def _prune(
        self, c: sqlite3.Connection, character_id: str, state: BodyState, now: datetime
    ) -> None:
        """効き終わって 48 時間たったパルスを消す(表が増え続けないように)。"""
        keep = {x.id for x in body.active_pulses(state.pulses, now)}
        gone = [x.id for x in state.pulses if x.id not in keep]
        if gone:
            c.executemany("DELETE FROM affect_pulses WHERE id = ?", [(g,) for g in gone])

    def _feelings(self, c: sqlite3.Connection, character_id: str) -> list[Feeling]:
        return [
            Feeling(
                id=r["id"],
                kind=r["kind"],
                intensity=float(r["intensity"]),
                at=from_iso(r["at"]),
                half_life_min=float(r["half_life_min"]),
                target=r["target"],
                reason=r["reason"],
                source=r["source"],
            )
            for r in c.execute(
                "SELECT * FROM affect_feelings WHERE character_id = ? AND status = 'active' "
                "ORDER BY at",
                (character_id,),
            )
        ]

    def _prune_feelings(self, c: sqlite3.Connection, character_id: str, now: datetime) -> None:
        """薄れきって 48 時間たった気持ちを消す(気持ちタブで、その日の分は見せるため残す)。

        取り消した・初期化した気持ちとパルス(PR6)も、48 時間たったら消す
        (気持ちタブに出すのは 48 時間分。それより前のパルスは、戻しても効き終わっている)。
        """
        horizon = now - timedelta(hours=48)
        gone = [
            (f.id,)
            for f in self._feelings(c, character_id)
            if f.at < horizon and feelings.intensity_now(f, now) < feelings.FADED
        ]
        if gone:
            c.executemany("DELETE FROM affect_feelings WHERE id = ?", gone)
        for table in ("affect_feelings", "affect_pulses"):
            c.execute(
                f"DELETE FROM {table} WHERE character_id = ? "  # noqa: S608
                "AND status IN ('undone', 'reset') AND at < ?",
                (character_id, to_iso(horizon)),
            )

    def _cooled(self, c: sqlite3.Connection, character_id: str, rule: str, now: datetime) -> bool:
        """そのルールが前に当たってから、間を空ける時間がたったか。"""
        row = c.execute(
            "SELECT max(at) AS last FROM affect_feelings "
            "WHERE character_id = ? AND source = ? AND status = 'active'",
            (character_id, "rule:" + rule),
        ).fetchone()
        if not row or not row["last"]:
            return True
        minutes = (now - from_iso(row["last"])).total_seconds() / 60
        return minutes >= rules.cooldown_of(rule)

    def _record(
        self,
        c: sqlite3.Connection,
        character_id: str,
        a: Appraisal,
        p: BodyParams,
        state: BodyState,
        now: datetime,
        *,
        source: str,
        message_id: str | None,
    ) -> dict[str, Any]:
        """きっかけ1つから気持ちを1件作り、その気持ちが出すホルモンも記録する。

        強さ = きっかけの強さ × 体の感じやすさ(今のホルモンの値で決まる)。
        出したパルスは state にも足すので、同じターンの次のきっかけの感じやすさに効く。
        """
        lv = body.levels(state, now, p)
        kind = feelings.KINDS[a.kind]
        g = feelings.gain(a.kind, lv, p)
        intensity = max(0.0, min(1.0, a.strength * g))
        fid = uuid.uuid4().hex
        c.execute(
            "INSERT INTO affect_feelings(id, character_id, kind, intensity, half_life_min, at, "
            "target, reason, source, message_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                fid,
                character_id,
                a.kind,
                intensity,
                kind.half_life_min,
                to_iso(now),
                a.target,
                a.reason,
                source,
                message_id,
            ),
        )
        for hormone, per in kind.secretes.items():
            x = body.make_pulse(
                hormone, per * intensity, now, p, source=f"feeling:{a.kind}", id=uuid.uuid4().hex
            )
            state.pulses.append(x)
            c.execute(
                "INSERT INTO affect_pulses(id, character_id, hormone, amount, half_life_min, at, "
                "source, emotion_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    x.id,
                    character_id,
                    x.hormone,
                    x.amount,
                    x.half_life_min,
                    to_iso(x.at),
                    x.source,
                    fid,
                ),
            )
        return {
            "id": fid,
            "kind": a.kind,
            "intensity": round(intensity, 3),
            "gain": round(g, 3),
            "target": a.target,
            "reason": a.reason,
            "source": source,
        }

    def _known_people(self, c: sqlite3.Connection) -> list[str]:
        """記憶にある人物の名前(嫉妬の相手を見つけるため)。記憶の表がまだ無くても動くように。"""
        try:
            return [
                r["label"]
                for r in c.execute(
                    "SELECT label FROM mem_nodes WHERE kind = 'person' AND status = 'active'"
                )
            ]
        except sqlite3.Error:
            return []

    # --- 外から呼ぶもの ---

    def on_turn(
        self,
        character_id: str | None,
        text: str | None,
        message_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """ターンの始まり(マスターの発言、または起動時の挨拶)。

        1. 前に話してからの時間・時刻・話し続けている時間から、きっかけを探す(久しぶり・深夜など)
        2. 発言があれば、言葉の手がかりからもきっかけを探す(ありがとう・疲れた など)
        3. 間を空ける時間がたったルールだけ、気持ちにする(感じやすさを掛け、ホルモンを出す)
        4. 「起きている」ことを記録する(睡眠圧を確定し、話し続けている区間を更新)
        生まれた気持ちの一覧を返す。失敗しても会話は止めない(空の一覧を返す)。
        """
        p = self._params(character_id)
        if p is None or character_id is None:
            return []
        now = self._clock()
        made: list[dict[str, Any]] = []
        try:
            with self._db() as c:
                p = self._with_drift(c, character_id, p)
                state = self._load(c, character_id)
                row = c.execute(
                    "SELECT streak_start FROM affect_state WHERE character_id = ?",
                    (character_id,),
                ).fetchone()
                last = state.sleep.at if state.sleep else None
                gap_h = (now - last).total_seconds() / 3600 if last else None
                # 30分以上空いたら、話し続けている区間はそこで切れたとみなす
                continuing = gap_h is not None and gap_h < 0.5
                streak_start = (
                    from_iso(row["streak_start"])
                    if continuing and row and row["streak_start"]
                    else now
                )
                ctx = Context(
                    gap_hours=gap_h,
                    late_night=body.in_night(now, p),
                    streak_hours=(now - streak_start).total_seconds() / 3600,
                    known_people=self._known_people(c) if text else (),
                )
                found = rules.appraise_time(ctx)
                if text:
                    found += rules.appraise_text(text, ctx)
                found = self._scale_by_relation(c, character_id, found)
                fired: set[str] = set()
                for a in found:
                    # 同じルールから2つの気持ち(喜び＋寂しさ など)が出ることがあるので、
                    # 間を空ける判定はこのターンで最初に見たときだけ行う
                    if a.rule not in fired and not self._cooled(c, character_id, a.rule, now):
                        continue
                    fired.add(a.rule)
                    made.append(
                        self._record(
                            c,
                            character_id,
                            a,
                            p,
                            state,
                            now,
                            source="rule:" + a.rule,
                            message_id=message_id,
                        )
                    )
                if text and (last is None or last < self._day_start(now, p)):
                    # その日初めて話しかけてくれた:親しさをほんの少し(ルール。1日1回)
                    self._change_relation(
                        c,
                        character_id,
                        p,
                        now,
                        0.0,
                        relationship.FIRST_OF_DAY,
                        reason="今日も話しかけてくれた",
                        source="rule:first_of_day",
                        message_id=message_id,
                    )
                state = body.touch(state, now, p)
                assert state.sleep is not None
                self._save_sleep(c, character_id, state.sleep, now)
                c.execute(
                    "UPDATE affect_state SET streak_start = ? WHERE character_id = ?",
                    (to_iso(streak_start), character_id),
                )
                self._update_allostasis(c, character_id, p, state, now)
                self._prune(c, character_id, state, now)
                self._prune_feelings(c, character_id, now)
        except sqlite3.Error:
            log.exception("気持ちの記録に失敗しました(会話は続けます)")
            return []
        return made

    def _update_allostasis(
        self,
        c: sqlite3.Connection,
        character_id: str,
        p: BodyParams,
        state: BodyState,
        now: datetime,
    ) -> None:
        """長期の揺らぎを見直す(数時間に1回。allostasis.py)。

        直近24時間のストレスの量から「目指す揺らぎ」を決め、前回からの日数分だけ近づける。
        保存するのはコルチゾールの揺らぎだけ(親しさによるオキシトシンのずれは、毎回計算する)。
        """
        row = c.execute(
            "SELECT drift, drift_at FROM affect_state WHERE character_id = ?", (character_id,)
        ).fetchone()
        if row is None:
            return
        last = from_iso(row["drift_at"]) if row["drift_at"] else None
        if last is not None and now - last < timedelta(hours=allostasis.UPDATE_EVERY_HOURS):
            return
        stored = {k: float(v) for k, v in json.loads(row["drift"] or "{}").items()}
        days = (now - last).total_seconds() / 86400 if last else 0.0
        goal = allostasis.target(allostasis.daily_stress(state, now, p))
        new = allostasis.step(stored.get("cortisol", 0.0), goal, days)
        if new >= 1e-4:
            stored["cortisol"] = round(new, 5)
        else:
            stored.pop("cortisol", None)
        c.execute(
            "UPDATE affect_state SET drift = ?, drift_at = ? WHERE character_id = ?",
            (json.dumps(stored), to_iso(now), character_id),
        )

    def _scale_by_relation(
        self, c: sqlite3.Connection, character_id: str, found: list[Appraisal]
    ) -> list[Appraisal]:
        """関係で、きっかけの強さを変える(relationship.py)。

        - 嫉妬: 親しいほど強い
        - きつい言葉の悲しみ・拗ね: 信頼しているほど弱い(悪意がないと分かっている)
        """
        trust, closeness = self._relation(c, character_id)
        out: list[Appraisal] = []
        for a in found:
            if a.kind == "jealousy":
                a = replace(a, strength=a.strength * relationship.jealousy_scale(closeness))
            elif a.rule == "harsh":
                a = replace(a, strength=a.strength * relationship.harsh_scale(trust))
            out.append(a)
        return out

    def active(self, character_id: str | None) -> bool:
        """このキャラに疑似感情があるか(キャラなし・無効・Pack が無いなら False)。"""
        return character_id is not None and self._params(character_id) is not None

    def on_break(
        self,
        character_id: str | None,
        judged: BreakAffect,
        episode_id: str | None = None,
        message_id: str | None = None,
    ) -> dict[str, Any] | None:
        """会話の区切りの判定(記憶づくりに相乗り。judge.py)を記録する。

        - 気持ち: 1件ずつ記録する(感じやすさを掛け、ホルモンを出す。ルールの気持ちと同じ扱い)。
          同じ種類・相手の気持ちがすでにあれば、読むときに 1−Π(1−i) でまとまる(上書きしない)
        - 関係: 信頼・親しさを動かし、理由・節目と一緒に履歴へ
        どの出来事の判定かを episode_id で残す。記録したものを返す(キャラなしなら None)。
        """
        p = self._params(character_id)
        if p is None or character_id is None or judged.empty:
            return None
        now = self._clock()
        with self._db() as c:
            if message_id and self._judged_before(c, character_id, message_id):
                # 同じ会話をもう一度判定した(記憶の作り直し)。気持ちも関係も二重には動かさない
                return None
            p = self._with_drift(c, character_id, p)
            state = self._load(c, character_id)
            made = []
            for e in judged.emotions:
                a = Appraisal("extract", e.kind, e.intensity, e.reason, e.target)
                row = self._record(
                    c, character_id, a, p, state, now, source="extract", message_id=message_id
                )
                c.execute(
                    "UPDATE affect_feelings SET episode_id = ? WHERE id = ?",
                    (episode_id, row["id"]),
                )
                made.append(row)
            changed = self._change_relation(
                c,
                character_id,
                p,
                now,
                judged.trust,
                judged.closeness,
                reason=judged.reason or (judged.milestone or ""),
                source="extract",
                episode_id=episode_id,
                message_id=message_id,
                milestone=judged.milestone,
            )
        return {"feelings": made, "relationship": changed}

    @staticmethod
    def _judged_before(c: sqlite3.Connection, character_id: str, message_id: str) -> bool:
        for table in ("affect_feelings", "relationship_events"):
            row = c.execute(
                f"SELECT 1 FROM {table} WHERE character_id = ? AND message_id = ? "  # noqa: S608
                "AND source = 'extract' LIMIT 1",
                (character_id, message_id),
            ).fetchone()
            if row:
                return True
        return False

    def relationship(self, character_id: str, limit: int = 20) -> dict[str, Any]:
        """今の信頼・親しさと、最近の変化の履歴(新しい順)。"""
        with self._db() as c:
            trust, closeness = self._relation(c, character_id)
            rows = c.execute(
                "SELECT * FROM relationship_events WHERE character_id = ? AND status = 'active' "
                "ORDER BY at DESC LIMIT ?",
                (character_id, limit),
            ).fetchall()
        return {
            "trust": round(trust, 4),
            "closeness": round(closeness, 4),
            "history": [
                {
                    "id": r["id"],
                    "at": r["at"],
                    "d_trust": round(float(r["d_trust"]), 4),
                    "d_closeness": round(float(r["d_closeness"]), 4),
                    "trust": round(float(r["trust_after"]), 4),
                    "closeness": round(float(r["closeness_after"]), 4),
                    "reason": r["reason"],
                    "source": r["source"],
                    "milestone": r["milestone"],
                    "episode_id": r["episode_id"],
                }
                for r in rows
            ],
        }

    def on_activity(self, character_id: str | None) -> None:
        """発言の中身を見ずに「起きている」ことだけを記録する(PR1 からの呼び方。on_turn と同じ)。"""
        self.on_turn(character_id, None)

    def on_reply(
        self, character_id: str | None, tags: list[str], message_id: str | None = None
    ) -> list[dict[str, Any]]:
        """エヴァが返答に書いた感情タグを、弱い気持ちとして記録する(自己申告なので弱く)。"""
        p = self._params(character_id)
        if p is None or character_id is None or not tags:
            return []
        now = self._clock()
        made: list[dict[str, Any]] = []
        try:
            with self._db() as c:
                p = self._with_drift(c, character_id, p)
                state = self._load(c, character_id)
                for a in rules.appraise_tags(tags):
                    made.append(
                        self._record(
                            c, character_id, a, p, state, now, source=a.rule, message_id=message_id
                        )
                    )
        except sqlite3.Error:
            log.exception("気持ちの記録に失敗しました(会話は続けます)")
            return []
        return made

    def feel(
        self,
        character_id: str,
        kind: str,
        strength: float,
        *,
        target: str | None = None,
        reason: str = "",
        source: str = "manual",
    ) -> dict[str, Any] | None:
        """気持ちを1件、手で起こす(確認用 API。PR4 からは区切りの LLM 判定もここを通る)。"""
        if kind not in feelings.KINDS:
            raise ValueError(f"知らない気持ちの種類です: {kind!r}")
        p = self._params(character_id)
        if p is None:
            return None
        now = self._clock()
        with self._db() as c:
            p = self._with_drift(c, character_id, p)
            state = self._load(c, character_id)
            a = Appraisal(source, kind, strength, reason, target)
            return self._record(c, character_id, a, p, state, now, source=source, message_id=None)

    def pulse(
        self,
        character_id: str,
        hormone: str,
        amount: float,
        *,
        source: str,
        half_life_min: float | None = None,
        emotion_id: str | None = None,
    ) -> dict[str, Any] | None:
        """ホルモンを上げ下げする。効きやすさを掛けた量を保存し、保存した行を返す。"""
        p = self._params(character_id)
        if p is None:
            return None
        now = self._clock()
        x = body.make_pulse(
            hormone,
            amount,
            now,
            p,
            source=source,
            half_life_min=half_life_min,
            id=uuid.uuid4().hex,
        )
        with self._db() as c:
            c.execute(
                "INSERT INTO affect_pulses(id, character_id, hormone, amount, half_life_min, at, "
                "source, emotion_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    x.id,
                    character_id,
                    x.hormone,
                    x.amount,
                    x.half_life_min,
                    to_iso(x.at),
                    x.source,
                    emotion_id,
                ),
            )
        return {
            "id": x.id,
            "hormone": x.hormone,
            "amount": round(x.amount, 4),
            "half_life_min": x.half_life_min,
            "at": to_iso(x.at),
            "source": x.source,
        }

    def _read(
        self, character_id: str, p: BodyParams
    ) -> tuple[datetime, BodyParams, BodyState, dict[str, float], list[feelings.Current]]:
        now = self._clock()
        with self._db() as c:
            p = self._with_drift(c, character_id, p)
            state = self._load(c, character_id)
            fs = self._feelings(c, character_id)
        return now, p, state, body.levels(state, now, p), feelings.current(fs, now)

    def _relation_of(self, character_id: str) -> tuple[float, float]:
        with self._db() as c:
            return self._relation(c, character_id)

    def inner_state(self, character_id: str | None, name: str) -> tuple[str, dict[str, Any]] | None:
        """このターンの内面メモ(プロンプトに入れる文)と、観測ログに残す要約。

        name はキャラの表示名。キャラなし・無効・読めないときは None(メモなしで返答する)。
        """
        p = self._params(character_id)
        if p is None or character_id is None:
            return None
        try:
            now, p, state, lv, cur = self._read(character_id, p)
        except sqlite3.Error:
            log.exception("気持ちを読めませんでした(内面メモなしで返答します)")
            return None
        pad = feelings.pad_summary(body.body_pad(lv, p), cur)
        rel = self._relation_of(character_id)
        text = memo.compose(name, lv, p, cur, rel)
        summary = {
            "pad": [round(x, 3) for x in pad],
            "hormones": {k: round(v, 3) for k, v in lv.items()},
            "feelings": [
                {"kind": f.kind, "target": f.target, "intensity": round(f.intensity, 3)}
                for f in cur[: memo.MAX_FEELINGS]
            ],
            # 脳波モード(返答の直前なので、たいてい β。声の速さ・ささやきの判断の記録として)
            "waves": self._mood(now, p, state, lv, cur)["waves"],
            "relationship": {"trust": round(rel[0], 3), "closeness": round(rel[1], 3)},
        }
        return text, summary

    def _mood(
        self,
        now: datetime,
        p: BodyParams,
        state: BodyState,
        lv: Mapping[str, float],
        cur: list[feelings.Current],
    ) -> dict[str, Any]:
        last = state.sleep.at if state.sleep else None
        idle_min = (now - last).total_seconds() / 60 if last else None
        w = waves.compute(lv, p, now, idle_min)
        pad = feelings.pad_summary(body.body_pad(lv, p), cur)
        face, strength = feelings.idle_face(pad, cur)
        if w.dominant == "gamma" and face == "neutral":
            face, strength = "joy", 0.35  # 高揚:目を輝かせる
        return {
            "waves": w.to_json(),
            # アバターの状態(待機中だけ使う)。None なら今までどおり
            "avatar": MODE_OF.get(w.dominant),
            "idle_face": face,
            "idle_face_strength": round(strength, 3),
            # 文ごとの表情の推測が「ふつう」のとき寄せる顔(強い気持ちがあるときだけ)
            "bias_face": feelings.bias_face(cur),
            # 声をささやきにするか(まどろみ・眠り、またはマスターの就寝時間帯)
            "whisper": w.dominant in ("theta", "delta") or body.in_night(now, p),
            "speed": round(w.speed, 3),
            "idle_minutes": None if idle_min is None else round(idle_min, 1),
        }

    def mood(self, character_id: str | None) -> dict[str, Any] | None:
        """今の脳波モードと、アバター・声への指示。キャラなし・無効なら None。"""
        p = self._params(character_id)
        if p is None or character_id is None:
            return None
        try:
            now, p, state, lv, cur = self._read(character_id, p)
        except sqlite3.Error:
            log.exception("気分を読めませんでした")
            return None
        return {"character_id": character_id, "at": to_iso(now)} | self._mood(
            now, p, state, lv, cur
        )

    def snapshot(self, character_id: str | None, name: str | None = None) -> dict[str, Any] | None:
        """今の体の状態と気持ち。キャラなし・無効なら None。"""
        p = self._params(character_id)
        if p is None or character_id is None:
            return None
        now, p, state, lv, cur = self._read(character_id, p)
        bpad = body.body_pad(lv, p)
        pad = feelings.pad_summary(bpad, cur)
        live = [
            x
            for x in state.pulses
            if abs(body.decay(x.amount, x.half_life_min, (now - x.at).total_seconds() / 60))
            >= body.NEGLIGIBLE
        ]
        return {
            "character_id": character_id,
            "at": to_iso(now),
            "hormones": {
                name_: {
                    "label": body.LABELS[name_],
                    "value": round(lv[name_], 3),
                    # 基準点(リズムで決まるものは昼の値)。値との差が「今の揺れ」
                    "set_point": round(_set_point(name_, p), 3),
                }
                for name_ in body.HORMONES
            },
            # pad = 表情と声に使う要約(体＋気持ち)。pad_body = 体の層だけの PAD
            "pad": {"P": round(pad[0], 3), "A": round(pad[1], 3), "D": round(pad[2], 3)},
            "pad_body": {"P": round(bpad[0], 3), "A": round(bpad[1], 3), "D": round(bpad[2], 3)},
            "feelings": [
                {
                    "kind": f.kind,
                    "label": f.label,
                    "target": f.target,
                    "intensity": round(f.intensity, 3),
                    "reasons": list(f.reasons),
                }
                for f in cur
            ],
            "memo": memo.compose(name or character_id, lv, p, cur, self._relation_of(character_id)),
            "relationship": self.relationship(character_id, limit=10),
            # 長期の揺らぎ(何日もストレスが続くと、コルチゾールの基準点が少し上がる。PR5)
            "allostasis": {"cortisol": round(p.drift.get("cortisol", 0.0), 4)},
            "mood": self._mood(now, p, state, lv, cur),
            "last_active_at": to_iso(state.sleep.at) if state.sleep else None,
            "active_pulses": len(live),
        }

    # --- 気持ちタブ(PR6): 線・履歴・取り消し・初期化 ---

    def history(
        self, character_id: str | None, hours: int = 24, step_min: int = 15
    ) -> dict[str, Any] | None:
        """気持ちタブに出すもの。キャラなし・無効なら None。

        - curves: ホルモン7つの、直近 hours 時間の線(step_min 分ごと)。
          保存してあるパルスから「その時刻の値」を計算し直す(読むときの計算と同じ式)。
          睡眠圧だけは最後に話した時刻からしか分からない(それより前は None。線を描かない)
        - feelings: 直近 48 時間の気持ち1件ずつ(取り消した・初期化したものも。新しい順)
        - relationship: 今の信頼・親しさ、初期値、変化の履歴(取り消したものも。新しい順)
        """
        p = self._params(character_id)
        if p is None or character_id is None:
            return None
        now = self._clock()
        with self._db() as c:
            p = self._with_drift(c, character_id, p)
            state = self._load(c, character_id)
            feeling_rows = c.execute(
                "SELECT * FROM affect_feelings WHERE character_id = ? AND at >= ? "
                "ORDER BY at DESC, rowid DESC",
                (character_id, to_iso(now - timedelta(hours=48))),
            ).fetchall()
            trust, closeness = self._relation(c, character_id)
            rel_rows = c.execute(
                "SELECT * FROM relationship_events WHERE character_id = ? "
                "ORDER BY at DESC, rowid DESC LIMIT 200",
                (character_id,),
            ).fetchall()
        times: list[str] = []
        series: dict[str, list[float | None]] = {k: [] for k in body.HORMONES}
        steps = max(1, hours * 60 // step_min)
        last = state.sleep.at if state.sleep else None
        for i in range(steps, -1, -1):
            t = now - timedelta(minutes=i * step_min)
            lv = body.levels(state, t, p)
            times.append(to_iso(t))
            for k in body.HORMONES:
                if k == "sleep_pressure" and (last is None or t < last):
                    series[k].append(None)
                else:
                    series[k].append(round(lv[k], 3))
        return {
            "character_id": character_id,
            "at": to_iso(now),
            "curves": {
                "at": times,
                "step_min": step_min,
                "hormones": series,
                "labels": dict(body.LABELS),
                "set_points": {k: round(_set_point(k, p), 3) for k in body.HORMONES},
            },
            "feelings": [_feeling_row(r, now) for r in feeling_rows],
            "relationship": {
                "trust": round(trust, 4),
                "closeness": round(closeness, 4),
                "init": {
                    "trust": relationship.TRUST_INIT,
                    "closeness": relationship.CLOSENESS_INIT,
                },
                "events": [_relation_row(r) for r in rel_rows],
            },
        }

    def undo(self, character_id: str, target: str, item_id: str) -> dict[str, Any]:
        """判定1件を「間違い」として取り消す(行は消さず status を undone にする。元に戻せる)。

        target は feeling(気持ち1件。それが出したパルスも一緒に)か relation(関係の変化1件)。
        """
        return self._flip(character_id, target, item_id, "active", "undone")

    def redo(self, character_id: str, target: str, item_id: str) -> dict[str, Any]:
        """取り消した判定を元に戻す。"""
        return self._flip(character_id, target, item_id, "undone", "active")

    def _flip(
        self, character_id: str, target: str, item_id: str, before: str, after: str
    ) -> dict[str, Any]:
        """行の status を before → after に変える。合う行が無ければ LookupError。"""
        if target not in ("feeling", "relation"):
            raise ValueError("target は feeling か relation")
        now = self._clock()
        with self._db() as c:
            if target == "feeling":
                n = c.execute(
                    "UPDATE affect_feelings SET status = ? "
                    "WHERE id = ? AND character_id = ? AND status = ?",
                    (after, item_id, character_id, before),
                ).rowcount
                if n:
                    # その気持ちが出したホルモンも一緒に(体への効き目ごと打ち消す)
                    c.execute(
                        "UPDATE affect_pulses SET status = ? "
                        "WHERE emotion_id = ? AND character_id = ? AND status = ?",
                        (after, item_id, character_id, before),
                    )
            else:
                n = c.execute(
                    "UPDATE relationship_events SET status = ? "
                    # 初期化の印は取り消せない(取り消すと、初期化する前の値に戻せないため)
                    "WHERE id = ? AND character_id = ? AND status = ? AND source <> 'reset'",
                    (after, item_id, character_id, before),
                ).rowcount
                if n:
                    self._replay_relation(c, character_id, now)
            if not n:
                verb = "取り消せる" if after == "undone" else "元に戻せる"
                raise LookupError(f"{verb}判定が見つかりません: {item_id}")
            trust, closeness = self._relation(c, character_id)
        return {
            "target": target,
            "id": item_id,
            "status": after,
            "relationship": {"trust": round(trust, 4), "closeness": round(closeness, 4)},
        }

    def _replay_relation(self, c: sqlite3.Connection, character_id: str, now: datetime) -> None:
        """信頼・親しさを、初期値から「生きている変化」だけで計算し直す(取り消し・元に戻すのあと)。

        途中の1件を取り消すと、それより後の「変化後の値」もずれるので、順に足し直して書き換える。
        0〜1 の端で止める計算は記録したときと同じ(relationship.apply)。
        """
        t, k = relationship.TRUST_INIT, relationship.CLOSENESS_INIT
        rows = c.execute(
            "SELECT id, d_trust, d_closeness FROM relationship_events "
            "WHERE character_id = ? AND status = 'active' ORDER BY at, rowid",
            (character_id,),
        ).fetchall()
        for r in rows:
            t = relationship.apply(t, float(r["d_trust"]))
            k = relationship.apply(k, float(r["d_closeness"]))
            c.execute(
                "UPDATE relationship_events SET trust_after = ?, closeness_after = ? WHERE id = ?",
                (t, k, r["id"]),
            )
        c.execute(
            "INSERT INTO affect_state(character_id, trust, closeness, updated_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(character_id) DO UPDATE SET "
            "trust = excluded.trust, closeness = excluded.closeness, "
            "updated_at = excluded.updated_at",
            (character_id, t, k, to_iso(now)),
        )

    def reset(self, character_id: str) -> dict[str, Any]:
        """気持ちを初期状態に戻す(設定画面から。確認つき)。履歴は消さずに残す。

        - 今ある気持ちとパルス、取り消した判定: status を reset に(もう効かず、元にも戻せない)
        - 関係の変化: reset に。信頼・親しさは初期値へ。「初期化した」印を1行足す
        - 長期の揺らぎ(drift)も無しに。睡眠圧と最後に話した時刻は体のリズムなので残す
        """
        now = self._clock()
        with self._db() as c:
            counts = {}
            for table in ("affect_feelings", "affect_pulses", "relationship_events"):
                counts[table] = c.execute(
                    f"UPDATE {table} SET status = 'reset' "  # noqa: S608
                    "WHERE character_id = ? AND status IN ('active', 'undone')",
                    (character_id,),
                ).rowcount
            c.execute(
                "INSERT INTO affect_state(character_id, trust, closeness, drift, drift_at, "
                "streak_start, updated_at) VALUES (?, ?, ?, '{}', NULL, NULL, ?) "
                "ON CONFLICT(character_id) DO UPDATE SET trust = excluded.trust, "
                "closeness = excluded.closeness, drift = '{}', drift_at = NULL, "
                "streak_start = NULL, updated_at = excluded.updated_at",
                (character_id, relationship.TRUST_INIT, relationship.CLOSENESS_INIT, to_iso(now)),
            )
            c.execute(
                "INSERT INTO relationship_events(id, character_id, at, d_trust, d_closeness, "
                "trust_after, closeness_after, reason, source) "
                "VALUES (?, ?, ?, 0, 0, ?, ?, ?, 'reset')",
                (
                    uuid.uuid4().hex,
                    character_id,
                    to_iso(now),
                    relationship.TRUST_INIT,
                    relationship.CLOSENESS_INIT,
                    "気持ちを初期状態に戻した",
                ),
            )
        return {
            "character_id": character_id,
            "feelings": counts["affect_feelings"],
            "pulses": counts["affect_pulses"],
            "relationship_events": counts["relationship_events"],
        }


# 一番強い帯 → アバターの状態(待機中だけ。会話中は聞く・考える・話すが優先)
MODE_OF = {"delta": "sleeping", "theta": "drowsy", "gamma": "excited"}


def _feeling_row(r: sqlite3.Row, now: datetime) -> dict[str, Any]:
    """気持ちタブの気持ち1件。

    intensity = 生まれたときの強さ、now = 今の強さ(効いているものだけ。ほかは 0)。
    """
    f = Feeling(
        id=r["id"],
        kind=r["kind"],
        intensity=float(r["intensity"]),
        at=from_iso(r["at"]),
        half_life_min=float(r["half_life_min"]),
        target=r["target"],
        reason=r["reason"],
        source=r["source"],
    )
    kind = feelings.KINDS.get(f.kind)
    return {
        "id": f.id,
        "kind": f.kind,
        "label": kind.label if kind else f.kind,
        "at": r["at"],
        "intensity": round(f.intensity, 3),
        "now": round(feelings.intensity_now(f, now), 3) if r["status"] == "active" else 0.0,
        "target": f.target,
        "reason": f.reason,
        "source": f.source,
        "status": r["status"],
        "episode_id": r["episode_id"],
    }


def _relation_row(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": r["id"],
        "at": r["at"],
        "d_trust": round(float(r["d_trust"]), 4),
        "d_closeness": round(float(r["d_closeness"]), 4),
        "trust": round(float(r["trust_after"]), 4),
        "closeness": round(float(r["closeness_after"]), 4),
        "reason": r["reason"],
        "source": r["source"],
        "milestone": r["milestone"],
        "episode_id": r["episode_id"],
        "status": r["status"],
    }


def _set_point(name: str, p: BodyParams) -> float:
    if name in body.PULSED:
        return p.specs[name].set_point + p.drift.get(name, 0.0)
    if name == "melatonin":
        return p.melatonin_base
    return 0.0  # 睡眠圧は眠れば 0 へ戻る


def params_resolver(
    affect_of: Callable[[str], Mapping[str, Any] | None],
    rhythm: Mapping[str, Any],
) -> Callable[[str], BodyParams | None]:
    """キャラ ID → BodyParams を作る関数を返す。Pack が無い・壊れているキャラは None。

    affect_of はキャラの affect: 欄を返す(Pack が無ければ None、欄が無ければ {})。
    """

    def resolve(character_id: str) -> BodyParams | None:
        affect = affect_of(character_id)
        if affect is None:
            return None
        return body.params_from(affect, rhythm)

    return resolve
