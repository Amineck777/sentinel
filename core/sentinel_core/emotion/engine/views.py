"""今の状態を読む: 内面メモ(プロンプトに入れる文)、気分(脳波モード)、まとめ(snapshot)、関係性。"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sentinel_core.emotion import body, feelings, memo, waves
from sentinel_core.emotion.body import BodyParams, BodyState
from sentinel_core.emotion.engine.base import log, to_iso
from sentinel_core.emotion.engine.state import StateStore


class ViewsMixin(StateStore):
    """AffectEngine の一部。今の状態を読む(内面メモ・気分・まとめ)。"""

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


# 一番強い帯 → アバターの状態(待機中だけ。会話中は聞く・考える・話すが優先)
MODE_OF = {"delta": "sleeping", "theta": "drowsy", "gamma": "excited"}


def _set_point(name: str, p: BodyParams) -> float:
    if name in body.PULSED:
        return p.specs[name].set_point + p.drift.get(name, 0.0)
    if name == "melatonin":
        return p.melatonin_base
    return 0.0  # 睡眠圧は眠れば 0 へ戻る
