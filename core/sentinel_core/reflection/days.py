"""「その日」と「夜」の決め方(ADR 0129)。

- その日: 朝5時(reflection.day_boundary_hour)で区切る。深夜1時の会話は前の日に数える
  (マスターにとっては「今日の夜」の続きのため)
- 夜: 就寝時刻(affect.bed_time)から起床時刻(affect.wake_time)まで。
  疑似感情の生活リズムと同じ値を使い、設定を2か所に持たない

時刻は PC の時計(ローカル時刻)で判断する。DB の時刻(UTC の ISO 文字列)との変換もここに置く。
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

_HHMM = re.compile(r"^([01]?\d|2[0-4]):([0-5]\d)$")
_ISO = "%Y-%m-%dT%H:%M:%SZ"


def parse_hhmm(text: str, fallback: str) -> int:
    """「7:00」「24:00」を 0時からの分数にする。読めなければ fallback の値。"""
    for t in (text, fallback):
        m = _HHMM.match(str(t).strip())
        if m:
            return (int(m.group(1)) * 60 + int(m.group(2))) % (24 * 60)
    return 0


def day_of(t: datetime, boundary_hour: int) -> date:
    """時刻 t(ローカル)が属する「その日」。boundary_hour より前は前の日。"""
    return (t.astimezone() - timedelta(hours=boundary_hour)).date()


def is_night(t: datetime, bed_min: int, wake_min: int) -> bool:
    """t が就寝〜起床の間か。就寝が起床より遅い(24:00 と 7:00 など)ふつうの形も、
    就寝が日付をまたがない形(22:00〜6:00)も、0時をはさむかどうかで分けて判断する。
    """
    local = t.astimezone()
    m = local.hour * 60 + local.minute
    if bed_min == wake_min:
        return False  # 同じ時刻なら夜は無い(設定の書き間違いでも、ずっと夜にはしない)
    if bed_min < wake_min:
        return bed_min <= m < wake_min  # 例: 0:00〜7:00
    return m >= bed_min or m < wake_min  # 例: 22:00〜6:00


def to_iso(t: datetime) -> str:
    """DB に書く形(UTC、秒まで、末尾 Z)。"""
    return t.astimezone(UTC).strftime(_ISO)


def from_iso(text: str) -> datetime:
    """DB の時刻を UTC の datetime に戻す。"""
    return datetime.strptime(text, _ISO).replace(tzinfo=UTC)


def day_start(d: date, boundary_hour: int) -> datetime:
    """その日の始まり(ローカルの d 日 boundary_hour 時)を、時差つきの datetime で。"""
    naive = datetime(d.year, d.month, d.day, boundary_hour)
    return naive.astimezone()  # PC の時差を付ける


def month_day(d: date) -> str:
    """「12月21日」。振り返りの文や画面に出す。"""
    return f"{d.month}月{d.day}日"
