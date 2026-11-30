"""記憶の窓の「気持ち」タブ(PR6): 線・履歴、判定の取り消しとやり直し、初期化。"""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timedelta
from typing import Any

from sentinel_core.emotion import body, feelings, relationship
from sentinel_core.emotion.engine.base import from_iso, to_iso
from sentinel_core.emotion.engine.state import StateStore
from sentinel_core.emotion.engine.views import _set_point
from sentinel_core.emotion.feelings import Feeling


class TabMixin(StateStore):
    """AffectEngine の一部。記憶の窓の「気持ち」タブ(PR6)。"""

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
