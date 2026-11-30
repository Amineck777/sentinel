"""疑似感情の係(ADR 0118)。体の層の保存と読み出しを1か所に集める。

計算は body.py(DB に触らない)に任せ、ここは「DB から状態を読む → 計算 → 保存」だけを行う。
記憶の graph.py と同じく、疑似感情の表(affect_*)に書くのはこのクラスだけにする。

- on_activity: マスターが話しかけた(エヴァが起きている)ことを記録する。睡眠圧を確定させる
- pulse:       出来事でホルモンを上げ下げする(PR2 からは気持ちが呼ぶ。今は確認用 API から)
- snapshot:    今の体の状態(ホルモン7つ・PAD)を返す。読むときに経過時間から計算する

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
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sentinel_core.emotion import body
from sentinel_core.emotion.body import BodyParams, BodyState, Pulse, SleepState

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
        """保存してある長期の揺らぎ(PR5 で作る)を性質に重ねる。今は空のまま。"""
        row = c.execute(
            "SELECT drift FROM affect_state WHERE character_id = ?", (character_id,)
        ).fetchone()
        drift = json.loads(row["drift"]) if row and row["drift"] else {}
        if not drift:
            return p
        return replace(p, drift={k: float(v) for k, v in drift.items()})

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

    # --- 外から呼ぶもの ---

    def on_activity(self, character_id: str | None) -> None:
        """マスターが話しかけた。睡眠圧を今の値で確定させる(起きていた時間の分だけたまる)。

        失敗しても会話は止めない(疑似感情は会話の付け足しなので)。
        """
        p = self._params(character_id)
        if p is None or character_id is None:
            return
        now = self._clock()
        try:
            with self._db() as c:
                state = self._load(c, character_id)
                state = body.touch(state, now, p)
                assert state.sleep is not None
                self._save_sleep(c, character_id, state.sleep, now)
                self._prune(c, character_id, state, now)
        except sqlite3.Error:
            log.exception("体の層の記録に失敗しました(会話は続けます)")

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

    def snapshot(self, character_id: str | None) -> dict[str, Any] | None:
        """今の体の状態。キャラなし・無効なら None。"""
        p = self._params(character_id)
        if p is None or character_id is None:
            return None
        now = self._clock()
        with self._db() as c:
            p = self._with_drift(c, character_id, p)
            state = self._load(c, character_id)
        lv = body.levels(state, now, p)
        pad = body.body_pad(lv, p)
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
                name: {
                    "label": body.LABELS[name],
                    "value": round(lv[name], 3),
                    # 基準点(リズムで決まるものは昼の値)。値との差が「今の揺れ」
                    "set_point": round(_set_point(name, p), 3),
                }
                for name in body.HORMONES
            },
            "pad": {"P": round(pad[0], 3), "A": round(pad[1], 3), "D": round(pad[2], 3)},
            "last_active_at": to_iso(state.sleep.at) if state.sleep else None,
            "active_pulses": len(live),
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
