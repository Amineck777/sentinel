"""振り返り1回ごとの記録(reflection_runs。ADR 0129)。

1回の振り返りは、話しかけられると途中で止まり(paused)、次に空いたときに続きから進む。
どの手順まで済んだか(steps)・数字(stats)・かかった時間の合計(elapsed_ms)をここに残す。
読み返した発言の範囲(covered_from〜covered_to)は、次の回が「どこから読むか」の目印も兼ねる。
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sentinel_core.db.values import new_id

# 振り返りの手順(この順に進める)。名前は画面と記録で使う
STEPS = ("read", "memory", "measure", "fix", "lora", "diary")
STEP_LABELS = {
    "read": "読み返す",
    "memory": "記憶を片付ける",
    "measure": "ぶれを測る",
    "fix": "ぶれを直す",
    "lora": "学習データの候補を貯める",
    "diary": "今日の振り返りを書く",
}


@dataclass
class Run:
    id: str
    character_id: str | None
    day: str
    trigger: str
    status: str
    covered_from: str | None
    covered_to: str
    steps: dict[str, str] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)
    elapsed_ms: int = 0
    started_at: str = ""
    finished_at: str | None = None
    error: str | None = None

    def next_step(self) -> str | None:
        """まだ済んでいない最初の手順(全部済んでいれば None)。"""
        return next((s for s in STEPS if s not in self.steps), None)

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "character_id": self.character_id,
            "day": self.day,
            "trigger": self.trigger,
            "status": self.status,
            "covered_from": self.covered_from,
            "covered_to": self.covered_to,
            "steps": [
                {"name": s, "label": STEP_LABELS[s], "result": self.steps.get(s)} for s in STEPS
            ],
            "stats": self.stats,
            "elapsed_ms": self.elapsed_ms,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error": self.error,
        }


def _row(r: sqlite3.Row) -> Run:
    return Run(
        id=r["id"],
        character_id=r["character_id"],
        day=r["day"],
        trigger=r["trigger"],
        status=r["status"],
        covered_from=r["covered_from"],
        covered_to=r["covered_to"],
        steps=json.loads(r["steps"] or "{}"),
        stats=json.loads(r["stats"] or "{}"),
        elapsed_ms=int(r["elapsed_ms"] or 0),
        started_at=r["started_at"],
        finished_at=r["finished_at"],
        error=r["error"],
    )


class RunStore:
    """reflection_runs の読み書き。"""

    def __init__(self, db_path: Path) -> None:
        self._path = db_path

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path)) as c, c:
            c.row_factory = sqlite3.Row
            yield c

    def create(
        self,
        *,
        character_id: str | None,
        day: str,
        trigger: str,
        covered_from: str | None,
        covered_to: str,
        now: str,
    ) -> Run:
        rid = new_id()
        with self._tx() as c:
            c.execute(
                "INSERT INTO reflection_runs(id,character_id,day,trigger,status,covered_from,"
                "covered_to,started_at,updated_at) VALUES(?,?,?,?,'running',?,?,?,?)",
                (rid, character_id, day, trigger, covered_from, covered_to, now, now),
            )
        got = self.get(rid)
        assert got is not None
        return got

    def get(self, run_id: str) -> Run | None:
        with self._tx() as c:
            r = c.execute("SELECT * FROM reflection_runs WHERE id=?", (run_id,)).fetchone()
        return _row(r) if r else None

    def save(self, run: Run, now: str) -> None:
        """手順の結果・数字・時間・状態を書き戻す(1手順ごとに呼ぶ。止められても済んだ分は残る)。"""
        with self._tx() as c:
            c.execute(
                "UPDATE reflection_runs SET status=?, steps=?, stats=?, elapsed_ms=?, "
                "updated_at=?, finished_at=?, error=? WHERE id=?",
                (
                    run.status,
                    json.dumps(run.steps, ensure_ascii=False),
                    json.dumps(run.stats, ensure_ascii=False),
                    run.elapsed_ms,
                    now,
                    run.finished_at,
                    run.error,
                    run.id,
                ),
            )

    def unfinished(self, character_id: str | None) -> Run | None:
        """途中で止まった(または強制終了で running のまま残った)いちばん新しい回。"""
        with self._tx() as c:
            r = c.execute(
                "SELECT * FROM reflection_runs WHERE character_id IS ? "
                "AND status IN ('running','paused') ORDER BY started_at DESC LIMIT 1",
                (character_id,),
            ).fetchone()
        return _row(r) if r else None

    def has_day(self, character_id: str | None, day: str) -> bool:
        """その日の分の振り返りがあるか(済んだ回・途中の回のどちらでも)。"""
        with self._tx() as c:
            r = c.execute(
                "SELECT 1 FROM reflection_runs WHERE character_id IS ? AND day=? "
                "AND status IN ('running','paused','done') LIMIT 1",
                (character_id, day),
            ).fetchone()
        return r is not None

    def cursor(self, character_id: str | None) -> str | None:
        """次の回が読み始める時刻(いちばん新しい回の covered_to)。一度も無ければ None。"""
        with self._tx() as c:
            r = c.execute(
                "SELECT MAX(covered_to) AS t FROM reflection_runs WHERE character_id IS ? "
                "AND status IN ('running','paused','done')",
                (character_id,),
            ).fetchone()
        return str(r["t"]) if r and r["t"] else None

    def recent(self, character_id: str | None = None, limit: int = 14) -> list[Run]:
        """新しい順の記録(画面の一覧と、7晩の平均に使う)。"""
        with self._tx() as c:
            if character_id is None:
                rows = c.execute(
                    "SELECT * FROM reflection_runs ORDER BY started_at DESC LIMIT ?", (limit,)
                ).fetchall()
            else:
                rows = c.execute(
                    "SELECT * FROM reflection_runs WHERE character_id=? "
                    "ORDER BY started_at DESC LIMIT ?",
                    (character_id, limit),
                ).fetchall()
        return [_row(r) for r in rows]

    def mark_stale(self, run: Run, now_iso: str) -> None:
        """古すぎて続けない回を「済み(一部)」にする(残りの手順は skipped)。"""
        for s in STEPS:
            run.steps.setdefault(s, "skipped")
        run.status = "done"
        run.finished_at = now_iso
        run.error = run.error or "続きを行う前に時間がたちすぎたので、残りを省いた"
        self.save(run, now_iso)
