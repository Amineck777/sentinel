"""触れ合いの記録と、記憶への残し方(アバターに触れる機能。設計 v0.1「記憶」・ADR 0120 の PR4)。

触れた1回ずつは会話の履歴にも長期記憶にも入れない(数が多く、1回ずつでは意味が薄いため)。代わりに
  1. touch_log に1回ずつ書く(部位・押し方・連打の段階)
  2. 前の日の分を、1日1件の出来事(episodes)にまとめる。「どこを何回撫でられたか」を文にしたもので、
     大事さは低め(touch.summary_importance)。ほかの出来事と同じく、思い出したり、グラフでたどれたりする
  3. 今日の分は、会話のたびに system へ1行だけ入れる(「今日は頭を3回撫でられた」)。
     エヴァが話の流れでふと触れられるように。無理に話題にはさせない
  4. 古い行(touch.log_keep_days より前)は消す
を行う。まとめは LLM を使わず、決まった文の形で作る(速く、確実に、毎日同じ形になる)。
"""

from __future__ import annotations

import logging
import sqlite3
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from sentinel_core.db.values import new_id
from sentinel_core.emotion.engine.base import to_iso
from sentinel_core.memory import graph

log = logging.getLogger("sentinel.touch")

# まとめた出来事の session_id(会話のセッションではないことが分かるように)
SESSION_ID = "touch"
# 1日のまとめ・今日の1行に書く部位の数(多すぎると文が長くなる)
MAX_PARTS = 4

# 部位の日本語(service.py の _PART_WORDS と同じ。循環 import を避けてここにも持つ)
PART_WORDS = {
    "head": "頭",
    "hair": "髪",
    "face": "頬",
    "shoulder": "肩",
    "arm": "腕",
    "hand": "手",
    "chest": "胸",
    "belly": "お腹",
    "hip": "腰",
    "leg": "脚",
    "body": "体",
}
_STROKEABLE = frozenset({"head", "hair"})


def local_day(t: datetime) -> str:
    """利用者の PC の日付(YYYY-MM-DD)。日付の区切りは PC の時刻で決める。"""
    return t.astimezone().strftime("%Y-%m-%d")


def _phrase(part: str, gesture: str, n: int, strokes: int) -> str:
    """「頭を3回撫でられ(あわせて14往復)」のような句。"""
    where = PART_WORDS.get(part, "体")
    if gesture in ("stroke", "hold") and part in _STROKEABLE:
        extra = f"(あわせて{strokes // 2}往復)" if strokes >= 2 else ""
        return f"{where}を{n}回撫でられ{extra}"
    if gesture == "hold":
        return f"{where}に{n}回そっと手を置かれ"
    return f"{where}を{n}回つつかれ"


def describe(rows: list[sqlite3.Row]) -> tuple[list[str], bool]:
    """触れた行の並びを、多い順の句の並びにする。2つ目は「つつかれすぎた」ことがあったか。"""
    count: Counter[tuple[str, str]] = Counter()
    strokes: Counter[tuple[str, str]] = Counter()
    too_much = False
    for r in rows:
        # 撫でと長押し(頭・髪)はどちらも「撫でた」として1つに数える
        g = "stroke" if r["gesture"] == "hold" and r["part"] in _STROKEABLE else r["gesture"]
        key = (r["part"], g)
        count[key] += 1
        strokes[key] += int(r["strokes"] or 0)
        too_much = too_much or r["stage"] == "enough"
    phrases = [_phrase(p, g, n, strokes[(p, g)]) for (p, g), n in count.most_common(MAX_PARTS)]
    return phrases, too_much


def _join(phrases: list[str]) -> str:
    """句を「、」でつなぎ、最後を「た」で終える(撫でられ → 撫でられた)。"""
    return "、".join(phrases) + "た"


def day_summary(day: str, rows: list[sqlite3.Row]) -> str:
    """1日分のまとめの文(出来事の summary)。"""
    month, date = int(day[5:7]), int(day[8:10])
    phrases, too_much = describe(rows)
    text = f"{month}月{date}日、マスターがアバターの私に触れてきた。{_join(phrases)}。"
    if too_much:
        text += "何度もつつかれて、少し困った場面もあった。"
    return text


class TouchLog:
    """touch_log の読み書きと、1日のまとめ。TouchService と ChatService から使う。"""

    def __init__(
        self,
        db_path: Path,
        *,
        keep_days: int = 30,
        summary_importance: float = 0.2,
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    ) -> None:
        """db_path は SQLite のファイル。now は「いま」(テストで日付を進める)。"""
        self._db_path = db_path
        self._keep_days = keep_days
        self._importance = summary_importance
        self._now = now
        # キャラごとに「この日まではまとめ済み」を覚えておき、まとめの確認を1日1回にする
        self._done_day: dict[str, str] = {}

    def _connect(self) -> closing[sqlite3.Connection]:
        c = sqlite3.connect(self._db_path)
        c.row_factory = sqlite3.Row
        return closing(c)

    # --- 書く ---

    def add(self, cid: str, part: str, gesture: str, strokes: int, stage: str) -> None:
        """触れた1回を書く。前の日の分が残っていれば、先に出来事へまとめる。"""
        now = self._now()
        self.summarize_past(cid)
        with self._connect() as c, c:
            c.execute(
                "INSERT INTO touch_log(character_id, at, day, part, gesture, strokes, stage) "
                "VALUES(?,?,?,?,?,?,?)",
                (cid, to_iso(now), local_day(now), part, gesture, strokes, stage),
            )

    # --- 前の日の分を出来事にまとめる ---

    def summarize_past(self, cid: str) -> int:
        """今日より前で、まだまとめていない日を1日1件の出来事にする。作った件数を返す。

        同じ日のうちは2回目から何もしない(会話のたびに呼ばれるので、DB を見に行かない)。
        """
        today = local_day(self._now())
        if self._done_day.get(cid) == today:
            return 0
        made = 0
        with graph.connect(self._db_path) as c:
            days = [
                r["day"]
                for r in c.execute(
                    "SELECT DISTINCT day FROM touch_log "
                    "WHERE character_id=? AND summarized=0 AND day<? ORDER BY day",
                    (cid, today),
                )
            ]
            for day in days:
                rows = c.execute(
                    "SELECT * FROM touch_log WHERE character_id=? AND day=? AND summarized=0 "
                    "ORDER BY at",
                    (cid, day),
                ).fetchall()
                self._insert_episode(c, cid, day, rows)
                c.execute(
                    "UPDATE touch_log SET summarized=1 WHERE character_id=? AND day=?",
                    (cid, day),
                )
                made += 1
            # 古い行を消す(まとめ済みのものだけ。まとめた出来事は記憶に残っている)
            oldest = local_day(self._now() - timedelta(days=self._keep_days))
            c.execute("DELETE FROM touch_log WHERE summarized=1 AND day<?", (oldest,))
        self._done_day[cid] = today
        return made

    def _insert_episode(
        self, c: sqlite3.Connection, cid: str, day: str, rows: list[sqlite3.Row]
    ) -> None:
        """1日分を出来事として書き、記憶のグラフ(ノード・検索の索引・時間の順の線)にもつなぐ。"""
        eid = new_id()
        summary = day_summary(day, rows)
        batch = graph.Batch("system", "触れ合いの1日のまとめ")
        with graph.tracked(c, batch, "create", "episode", eid):
            c.execute(
                "INSERT INTO episodes(id, character_id, session_id, started_at, ended_at, summary,"
                " importance, source_message_ids, extractor_model, created_at, kind) "
                "VALUES(?,?,?,?,?,?,?,'[]',NULL,?,'normal')",
                (
                    eid,
                    cid,
                    SESSION_ID,
                    rows[0]["at"],
                    rows[-1]["at"],
                    summary,
                    self._importance,
                    to_iso(self._now()),
                ),
            )
        graph.index_text(c, "episode", eid, summary)
        graph.link_precedes(c, batch, eid)

    # --- 今日の1行(会話の system に入れる) ---

    def today_note(self, cid: str | None) -> str | None:
        """今日の触れ合いを1行にした文。今日まだ触れていなければ None。

        ついでに前の日の分をまとめる(触れずに話しただけの日にも、まとめが進むように)。
        """
        if not cid:
            return None
        try:
            self.summarize_past(cid)
            with self._connect() as c:
                rows = c.execute(
                    "SELECT * FROM touch_log WHERE character_id=? AND day=? ORDER BY at",
                    (cid, local_day(self._now())),
                ).fetchall()
        except sqlite3.Error:
            log.exception("触れ合いの記録を読めませんでした(今日の1行なしで返答します)")
            return None
        if not rows:
            return None
        phrases, too_much = describe(rows)
        extra = "何度もつつかれて少し困った。" if too_much else ""
        return (
            f"(今日の触れ合い: マスターに{_join(phrases)}。{extra}"
            "話の流れに合うときだけ、ふと触れてよい。自分から無理に話題にはしない)"
        )
