"""どのバックアップを残すか。日ごと・週ごと・月ごとに、いちばん新しい1つずつを残す。"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime, timedelta


def to_keep(times: Iterable[datetime], daily: int, weekly: int, monthly: int) -> set[datetime]:
    """残す回の時刻を返す。

    新しい順に見て、まだ見ていない日(週・月)の最初の1つを残す。同じ1つが日・週・月の
    どれにも当てはまってよい(取り始めたばかりのころは、ほとんどが重なる)。
    いちばん新しい1つと、そこから24時間以内の分は必ず残す(何かを試す前に「今すぐ取る」で
    取った分が、その晩の自動のバックアップで消えないように)。
    """
    ordered = sorted(set(times), reverse=True)
    rules: list[tuple[int, Callable[[datetime], object]]] = [
        (daily, lambda t: t.date()),
        (weekly, lambda t: t.isocalendar()[:2]),  # (年, 週番号)
        (monthly, lambda t: (t.year, t.month)),
    ]
    kept = {t for t in ordered if ordered[0] - t < timedelta(hours=24)}
    for count, bucket in rules:
        seen: set[object] = set()
        for t in ordered:
            key = bucket(t)
            if key in seen:
                continue
            if len(seen) >= count:
                break
            seen.add(key)
            kept.add(t)
    return kept
