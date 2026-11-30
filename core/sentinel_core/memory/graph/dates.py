"""日付と時間の扱い: いつの話かの正規化、ローカルの日付、有効期間からの状態、新しい順。"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from typing import Any

_WHEN = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")


def normalize_when(value: Any, today: date | None = None) -> str | None:
    """「いつから」の日付を "YYYY" / "YYYY-MM" / "YYYY-MM-DD" にそろえる(段階6)。

    会話では「2020年から」「先月から」のように細かさがまちまちなので、分かる細かさのまま残す。
    形が違う・ありえない日付・未来の日付(today より後)は None(使わない)。
    """
    if not isinstance(value, str):
        return None
    m = _WHEN.match(value.strip())
    if not m:
        return None
    y, mo, d = m.group(1), m.group(2), m.group(3)
    try:
        first = date(int(y), int(mo or 1), int(d or 1))  # 月・日が正しいかもここで見る
    except ValueError:
        return None
    if first.year < 1900 or (today is not None and first > today):
        return None
    return value.strip()


def local_day(stamp: str | None) -> str:
    """DB の UTC 時刻("…Z")を、利用者の PC の日付("YYYY-MM-DD")にする。読めなければ今日。"""
    try:
        t = datetime.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return datetime.now().astimezone().date().isoformat()
    return t.astimezone().date().isoformat()


def node_status(row: dict[str, Any]) -> str:
    """事実・出来事の行から、ノードの status を決める。

    しまった記憶(archived_at あり)は、行の status は active のまま(話題が合えば検索で
    思い出す)で、ノードだけ archived にする(固定枠・関係をたどる思い出し・グラフから外す)。
    """
    if row.get("archived_at") and row.get("status") == "active":
        return "archived"
    return str(row.get("status"))


def day_start(value: str | None) -> str | None:
    """ "YYYY" / "YYYY-MM" / "YYYY-MM-DD" / UTC 時刻を、その日付の初日("YYYY-MM-DD")にする。"""
    if not value:
        return None
    if "T" in value:
        return local_day(value)
    return "-".join([*value.split("-"), "01", "01"][:3])


def _period(n: dict[str, Any]) -> tuple[str | None, str | None, bool]:
    """グラフの点の「いつからいつまで」(期間で絞る画面用。段階6)と、期間で絞るときに出すか。

    - 事実: いつから(無ければ覚えた日)〜 いつまで(状況が変わった・予定の期限)
    - 出来事: 会話の始まり 〜 終わり
    - もの: 初めて出た日 〜(続いている)
    期間で絞るときに出さない(on_timeline = False)もの: 忘れた記憶、間違いだった古い版
    (置き換え済みで「いつまで」が無い)、まとめられたもの
    """
    status, kind = n["status"], n["kind"]
    if kind == "fact":
        start = day_start(n["valid_from"]) or local_day(n["created_at"])
        on = status != "forgotten" and (status != "superseded" or bool(n.get("changed_at")))
        return start, day_start(n["valid_to"]), on
    if kind == "episode":
        return day_start(n["valid_from"]), day_start(n["valid_to"]), status != "forgotten"
    return local_day(n["created_at"]), None, status in ("active", "archived")


def _when_key(row: dict[str, Any]) -> tuple[str, str]:
    """事実が「いつから」正しいかの並べ方。いつからが無ければ覚えた日。"""
    return (str(row.get("valid_from") or local_day(row.get("created_at"))), str(row["created_at"]))


def _newer_first(a: dict[str, Any], b: dict[str, Any]) -> tuple[str, str]:
    """2つの事実のうち (新しい方, 古い方) の ID。"""
    return (a["id"], b["id"]) if _when_key(a) >= _when_key(b) else (b["id"], a["id"])
