"""出来事を受けて状態を動かす: 発言(on_turn)、会話の区切り(on_break)、
返答の感情タグ(on_reply)、手で起こす気持ちとパルス(feel・pulse)。
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from sentinel_core.emotion import allostasis, body, feelings, relationship, rules
from sentinel_core.emotion.body import BodyParams, BodyState
from sentinel_core.emotion.engine.base import from_iso, log, to_iso
from sentinel_core.emotion.engine.state import StateStore
from sentinel_core.emotion.judge import BreakAffect
from sentinel_core.emotion.rules import Appraisal, Context


class EventsMixin(StateStore):
    """AffectEngine の一部。出来事を受けて状態を動かす。"""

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
        try:
            with self._db() as c:
                p = self._with_drift(c, character_id, p)
                state = self._load(c, character_id)
                last = state.sleep.at if state.sleep else None
                ctx, streak_start = self._turn_context(c, character_id, p, now, last, text)
                found = rules.appraise_time(ctx)
                if text:
                    found += rules.appraise_text(text, ctx)
                found = self._scale_by_relation(c, character_id, found)
                made = self._fire(c, character_id, found, p, state, now, message_id)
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
                self._stay_awake(c, character_id, p, state, now, streak_start)
        except sqlite3.Error:
            log.exception("気持ちの記録に失敗しました(会話は続けます)")
            return []
        return made

    def _turn_context(
        self,
        c: sqlite3.Connection,
        character_id: str,
        p: BodyParams,
        now: datetime,
        last: datetime | None,
        text: str | None,
    ) -> tuple[Context, datetime]:
        """1. きっかけを探すための状況(前に話してからの時間・深夜か・話し続けている時間)。

        (状況, 話し続けている区間の始まり)を返す。
        """
        row = c.execute(
            "SELECT streak_start FROM affect_state WHERE character_id = ?",
            (character_id,),
        ).fetchone()
        gap_h = (now - last).total_seconds() / 3600 if last else None
        # 30分以上空いたら、話し続けている区間はそこで切れたとみなす
        continuing = gap_h is not None and gap_h < 0.5
        streak_start = (
            from_iso(row["streak_start"]) if continuing and row and row["streak_start"] else now
        )
        ctx = Context(
            gap_hours=gap_h,
            late_night=body.in_night(now, p),
            streak_hours=(now - streak_start).total_seconds() / 3600,
            known_people=self._known_people(c) if text else (),
        )
        return ctx, streak_start

    def _fire(
        self,
        c: sqlite3.Connection,
        character_id: str,
        found: list[Appraisal],
        p: BodyParams,
        state: BodyState,
        now: datetime,
        message_id: str | None,
    ) -> list[dict[str, Any]]:
        """3. 間を空ける時間がたったルールだけ、気持ちにする。生まれた気持ちの一覧を返す。"""
        made: list[dict[str, Any]] = []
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
        return made

    def _stay_awake(
        self,
        c: sqlite3.Connection,
        character_id: str,
        p: BodyParams,
        state: BodyState,
        now: datetime,
        streak_start: datetime,
    ) -> None:
        """4. 「起きている」ことを記録する(睡眠圧を確定し、話し続けている区間を更新)。

        あわせて長期の揺らぎを見直し、効き終わったパルスと気持ちを捨てる。
        """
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
