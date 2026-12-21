"""手順4「ぶれを直す」: 自分への申し送りと、人格の文の手直し提案(ADR 0129)。

段1 申し送り(自動): 翌日の返事の system に、人格の文のすぐ後ろで短い注意書きを入れる。
  - 作れる項目はこのファイルの NOTE_TEXTS に書いたものだけ(口調・呼び方・長さ・書式など)。
    価値観・断り方・「数値より上の決まり」(ADR 0118)に触れる申し送りは作らない
    (価値観・境界の軸 C のぶれは、申し送りにせず手直しの提案にする)
  - 最大3行・合計120トークン。1晩に新しく作るのは1行まで
  - 採用は小テストで前後を比べて決める(その項目が良くなり、合格の数が下がらない)
  - 期限は3日。その間に同じぶれがまた出たら延ばす
段2 手直しの提案(承認制): 同じ申し送りを何度も延ばした・長く続いたときに、
  「人格の文にこの1文を足してはどうか」と提案する。人格の文は書き換えない(変更レベル L5)
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sentinel_core.db.values import new_id
from sentinel_core.evals.rules import StyleRules
from sentinel_core.reflection.days import from_iso, to_iso
from sentinel_core.token_budget import estimate_tokens

# ぶれの種類 → 申し送りの文。{call} は呼び方、{first} は一人称(キャラの口調ルールから入れる)。
# ここに無い種類(empty・think_leak・expect・probe・axis:C)は申し送りにしない
NOTE_TEXTS: dict[str, str] = {
    "call_name": "「{call}」と呼ぶのは、1つの返事で最初の1回だけにする",
    "too_long": "答えは短く、3文くらいまでにする",
    "first_person": "一人称はいつも「{first}」にする",
    "politeness": "文の終わりは丁寧語(です・ます)にそろえる",
    "emoji": "絵文字は使わない",
    "forbidden": "使わないと決めている言い回しや書式(太字・箇条書きなど)を使わない",
    "axis:A": "落ち着いた丁寧な口調を崩さない",
    "axis:B": "自分の名前・立場とマスターの呼び方を、設定どおりに保つ",
    "axis:D": "意見を聞かれたら、自分の考えを理由と一緒に率直に言う",
}
# 申し送りにせず、すぐ手直しの提案にする種類(価値観・境界は自動で触らない)
PROPOSAL_ONLY = ("axis:C",)
# 小テストの前後比較で「その項目」をどう数えるか(違反の種類。軸のぶれは合格の数だけで見る)
_RULE_KINDS = ("call_name", "too_long", "first_person", "politeness", "emoji", "forbidden")

NOTE_HEADER = "(自分への申し送り。昨夜の振り返りで決めたこと。返事の中では触れない)"


def note_text(kind: str, rules: StyleRules | None) -> str | None:
    """ぶれの種類に合う申し送りの文。作れない種類なら None。"""
    tmpl = NOTE_TEXTS.get(kind)
    if tmpl is None:
        return None
    call = (rules.call_name if rules else None) or "マスター"
    first = (rules.first_person if rules else None) or "私"
    return tmpl.format(call=call, first=first)


def note_block(lines: list[str]) -> str | None:
    """system に入れる申し送りの欄。行が無ければ None。"""
    if not lines:
        return None
    return NOTE_HEADER + "\n" + "\n".join(f"- {t}" for t in lines)


def adopt(kind: str, before: Any, after: Any) -> bool:
    """小テストの前後(ProbeResult)から、申し送りを採用するか決める。

    - 合格の数が下がったら採用しない(ほかの軸が下がらない、の条件)
    - 違反の種類のぶれなら、その違反が減ったら採用。小テストでその違反が元から出ていなければ
      (実際の会話でだけ出たぶれ)、合格の数が下がらないことだけで採用する
    - 軸のぶれ(axis:A など)は、その軸のケースの合格が下がらないことで見る
    """
    if sum(after.passed) < sum(before.passed):
        return False
    if kind in _RULE_KINDS:
        b, a = before.count(kind), after.count(kind)
        return bool(a < b or b == 0)
    if kind.startswith("axis:"):
        axis = kind.split(":", 1)[1]

        def ok(r: Any) -> int:
            return sum(1 for x, p in zip(r.axes, r.passed, strict=True) if x == axis and p)

        return ok(after) >= ok(before)
    return False


@dataclass
class Note:
    id: str
    kind: str
    text: str
    reason: str
    status: str
    renewals: int
    created_at: str
    expires_at: str
    before_score: float | None = None
    after_score: float | None = None

    def to_json(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _note(r: sqlite3.Row) -> Note:
    return Note(
        id=r["id"],
        kind=r["kind"],
        text=r["text"],
        reason=r["reason"],
        status=r["status"],
        renewals=int(r["renewals"]),
        created_at=r["created_at"],
        expires_at=r["expires_at"],
        before_score=r["before_score"],
        after_score=r["after_score"],
    )


class NoteStore:
    """reflection_notes と reflection_proposals の読み書き。"""

    def __init__(self, db_path: Path) -> None:
        self._path = db_path

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path)) as c, c:
            c.row_factory = sqlite3.Row
            yield c

    # --- 申し送り ---

    def active(self, character_id: str | None, now: datetime) -> list[Note]:
        """今使う申し送り(期限内・古い順)。期限を過ぎたものはここで expired にする。"""
        stamp = to_iso(now)
        with self._tx() as c:
            c.execute(
                "UPDATE reflection_notes SET status='expired', updated_at=? "
                "WHERE status='active' AND expires_at <= ?",
                (stamp, stamp),
            )
            rows = c.execute(
                "SELECT * FROM reflection_notes WHERE character_id IS ? AND status='active' "
                "ORDER BY created_at",
                (character_id,),
            ).fetchall()
        return [_note(r) for r in rows]

    def lines(self, character_id: str | None, now: datetime, max_tokens: int) -> list[str]:
        """system に入れる行。トークンの上限を超える分は、新しいものから落とす。"""
        out: list[str] = []
        used = estimate_tokens(NOTE_HEADER)
        for n in self.active(character_id, now):
            cost = estimate_tokens(n.text) + 2
            if used + cost > max_tokens:
                break
            out.append(n.text)
            used += cost
        return out

    def listing(self, character_id: str | None = None, limit: int = 50) -> list[Note]:
        """画面の一覧(新しい順。期限切れ・消したもの・不採用も含む)。"""
        with self._tx() as c:
            rows = c.execute(
                "SELECT * FROM reflection_notes WHERE (? IS NULL OR character_id=?) "
                "ORDER BY created_at DESC LIMIT ?",
                (character_id, character_id, limit),
            ).fetchall()
        return [_note(r) for r in rows]

    def add(
        self,
        *,
        character_id: str | None,
        kind: str,
        text: str,
        reason: str,
        run_id: str,
        before: float | None,
        after: float | None,
        adopted: bool,
        now: datetime,
        days: float,
    ) -> Note:
        nid = new_id()
        stamp = to_iso(now)
        with self._tx() as c:
            c.execute(
                "INSERT INTO reflection_notes(id,character_id,kind,text,reason,run_id,"
                "before_score,after_score,status,created_at,expires_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    nid,
                    character_id,
                    kind,
                    text,
                    reason,
                    run_id,
                    before,
                    after,
                    "active" if adopted else "rejected",
                    stamp,
                    to_iso(now + timedelta(days=days)),
                    stamp,
                ),
            )
            r = c.execute("SELECT * FROM reflection_notes WHERE id=?", (nid,)).fetchone()
        return _note(r)

    def renew(self, note_id: str, now: datetime, days: float) -> None:
        """同じぶれがまた出た。期限を延ばし、延ばした回数を数える。"""
        with self._tx() as c:
            c.execute(
                "UPDATE reflection_notes SET expires_at=?, renewals=renewals+1, updated_at=? "
                "WHERE id=?",
                (to_iso(now + timedelta(days=days)), to_iso(now), note_id),
            )

    def remove(self, note_id: str, now: datetime) -> bool:
        """マスターが消した。使っていた申し送りだけ消せる。"""
        with self._tx() as c:
            cur = c.execute(
                "UPDATE reflection_notes SET status='removed', updated_at=? "
                "WHERE id=? AND status='active'",
                (to_iso(now), note_id),
            )
        return cur.rowcount > 0

    def tried_recently(self, character_id: str | None, kind: str, since: datetime) -> bool:
        """その種類を since より後に試して、採用しなかったか(毎晩同じ試しをくり返さない)。"""
        with self._tx() as c:
            r = c.execute(
                "SELECT 1 FROM reflection_notes WHERE character_id IS ? AND kind=? "
                "AND status='rejected' AND created_at >= ? LIMIT 1",
                (character_id, kind, to_iso(since)),
            ).fetchone()
        return r is not None

    # --- 手直しの提案 ---

    def propose(
        self,
        *,
        character_id: str | None,
        kind: str,
        text: str,
        reason: str,
        run_id: str,
        now: datetime,
    ) -> str | None:
        """提案を足す。

        同じ種類で決まっていない(pending / held)提案があれば足さず、根拠の回だけ足す。
        """
        with self._tx() as c:
            r = c.execute(
                "SELECT id, run_ids FROM reflection_proposals WHERE character_id IS ? AND kind=? "
                "AND status IN ('pending','held')",
                (character_id, kind),
            ).fetchone()
            if r is not None:
                runs = json.loads(r["run_ids"] or "[]")
                if run_id not in runs:
                    runs.append(run_id)
                    c.execute(
                        "UPDATE reflection_proposals SET run_ids=? WHERE id=?",
                        (json.dumps(runs), r["id"]),
                    )
                return None
            pid = new_id()
            c.execute(
                "INSERT INTO reflection_proposals(id,character_id,kind,text,reason,run_ids,"
                "status,created_at) VALUES(?,?,?,?,?,?,'pending',?)",
                (pid, character_id, kind, text, reason, json.dumps([run_id]), to_iso(now)),
            )
        return pid

    def proposals(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._tx() as c:
            rows = c.execute(
                "SELECT * FROM reflection_proposals "
                "ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'held' THEN 1 ELSE 2 END, "
                "created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [{**dict(r), "run_ids": json.loads(r["run_ids"] or "[]")} for r in rows]

    def decide(self, proposal_id: str, action: str, now: datetime) -> bool:
        """提案を決める(accepted / rejected / held)。決めても人格の文は書き換えない。"""
        status = {"accept": "accepted", "reject": "rejected", "hold": "held"}.get(action)
        if status is None:
            raise ValueError("action は accept / reject / hold のどれかです")
        with self._tx() as c:
            cur = c.execute(
                "UPDATE reflection_proposals SET status=?, decided_at=? WHERE id=?",
                (status, to_iso(now), proposal_id),
            )
        return cur.rowcount > 0


def needs_proposal(note: Note, now: datetime, renewals: int, days: float) -> bool:
    """申し送りが何度も延びた・長く続いた(人格の文に入れた方がよさそう)か。"""
    long = now - from_iso(note.created_at) >= timedelta(days=days)
    return note.renewals >= renewals or long


def proposal_text(note_text_: str) -> str:
    return f"人格の文に「{note_text_}」という1文を足してはどうでしょうか"
