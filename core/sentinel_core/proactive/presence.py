"""マスターの様子を覚える係(ADR 0124 PR1。送り手のシェルは PR2)。

シェル(Rust)が30秒ごとに「最後に操作してから何秒」「全画面のアプリが前にあるか」
「アバター窓が見えているか」だけを POST /v1/presence で送ってくる。
窓の名前や画面の中身は受け取らない
(論点②: のぞき見に近く、軽さにも響くため)。

ここではその知らせを積み重ねて、きっかけ探しに要る形にする。
- 席を外していたか・いつ戻ったか(「おかえり」のきっかけ)
- 休まず作業を続けているのはいつからか(「少し休みませんか」のきっかけ)
知らせが途切れたら(シェルが無い・ブラウザで開発中など)「分からない」とみなす。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True)
class PresenceReport:
    """シェルからの知らせ1回分。"""

    idle_seconds: float  # 最後にキーボード・マウスを触ってからの秒数
    fullscreen: bool = False  # 全画面のアプリ(ゲーム・動画・発表)が前にあるか
    avatar_visible: bool = True  # アバター窓が見えているか(トレイにしまっていないか)


@dataclass(frozen=True)
class Return:
    """席を外して戻ってきた1回。at = 戻った時刻、away_min = 離れていた分数。"""

    at: datetime
    away_min: float


@dataclass(frozen=True)
class PresenceView:
    """きっかけ探しと黙る決まりに渡す、今の様子。"""

    known: bool  # シェルからの知らせが新しいか(False なら下の値は当てにしない)
    idle_min: float = 0.0
    fullscreen: bool = False
    avatar_visible: bool = True
    active_since: datetime | None = None  # 休まず操作が続いている始まり
    last_return: Return | None = None  # いちばん新しい「戻ってきた」


class PresenceTracker:
    def __init__(self, away_min: float, stale_min: float) -> None:
        self._away = timedelta(minutes=away_min)
        self._stale = timedelta(minutes=stale_min)
        self._report: PresenceReport | None = None
        self._received_at: datetime | None = None
        # 最後に操作した時刻(知らせの idle_seconds から逆算)
        self._last_input: datetime | None = None
        self._active_since: datetime | None = None
        self._last_return: Return | None = None

    def update(self, report: PresenceReport, now: datetime) -> None:
        """知らせを1回受け取る。"""
        last_input = now - timedelta(seconds=max(0.0, report.idle_seconds))
        prev = self._last_input
        if prev is None:
            # 初めての知らせ。今操作しているなら、ここから作業が続いているとみなす
            if report.idle_seconds * 1.0 < self._away.total_seconds():
                self._active_since = last_input
        elif last_input - prev >= self._away:
            # 前の操作から away_min 以上あいて、また操作した = 席を外して戻ってきた
            self._last_return = Return(
                at=last_input, away_min=(last_input - prev).total_seconds() / 60
            )
            self._active_since = last_input
        elif self._active_since is None:
            self._active_since = last_input
        # 時計のずれで後戻りしないよう、新しいほうを残す
        self._last_input = last_input if prev is None or last_input > prev else prev
        self._report = report
        self._received_at = now

    def note_chat(self, now: datetime) -> None:
        """チャットで話しかけられた(操作があったのと同じに扱う。シェルが無いときの手がかり)。"""
        if self._last_input is None or now > self._last_input:
            if self._last_input is not None and now - self._last_input >= self._away:
                self._last_return = Return(
                    at=now, away_min=(now - self._last_input).total_seconds() / 60
                )
                self._active_since = now
            self._last_input = now
            if self._active_since is None:
                self._active_since = now

    def view(self, now: datetime) -> PresenceView:
        if (
            self._report is None
            or self._received_at is None
            or now - self._received_at > self._stale
        ):
            return PresenceView(known=False, last_return=self._last_return)
        assert self._last_input is not None
        idle = max(0.0, (now - self._last_input).total_seconds() / 60)
        # 席を外している間は「作業が続いている」とは言わない
        active_since = self._active_since if idle * 60 < self._away.total_seconds() else None
        return PresenceView(
            known=True,
            idle_min=idle,
            fullscreen=self._report.fullscreen,
            avatar_visible=self._report.avatar_visible,
            active_since=active_since,
            last_return=self._last_return,
        )
