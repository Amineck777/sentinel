"""体・気持ち・関係性の状態の読み書き(低い層)。

疑似感情の表(affect_*)に書くのは、この係(AffectEngine)だけにする。
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from sentinel_core.emotion import body, feelings, relationship, rules
from sentinel_core.emotion.body import BodyParams, BodyState, Pulse, SleepState
from sentinel_core.emotion.engine.base import EngineBase, from_iso, to_iso
from sentinel_core.emotion.feelings import Feeling
from sentinel_core.emotion.rules import Appraisal


class StateStore(EngineBase):
    """AffectEngine の一部。体・気持ち・関係性の状態の読み書き(低い層)。"""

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
