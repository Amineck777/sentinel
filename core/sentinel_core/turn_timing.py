"""1ターンの返事にかかった時間を、段階ごとに測る(「返事が遅い」の原因を数字で見るため)。

チャットの返事は「検索 → 記憶を思い出す → 内面メモ → LLM が最初の1文字を返す → 生成しきる」
と進み、声がオンならその途中から「文ごとの音声合成」が並んで走る。どこで待たされているかを
感覚ではなく数字で見るため、各段階の時間をここに集めて観測ログ(turn_logs.timings)と
コアのログ1行に残す。

時間の表し方は2種類:
- marks(時刻): ターンの開始から何ミリ秒後にその出来事が起きたか(例: 最初の文字が出た)
- spans(所要): その段階に何ミリ秒かかったか(例: 記憶を思い出すのにかかった時間)
「いつ」と「どれだけ」を分けるのは、声の合成のように他と並んで走る段階があり、
所要の合計がターン全体の時間と一致しないため。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

# ログ1行と集計表で使う、段階の日本語名(並び順もこの順)。
# ここに無い名前も記録はできる(表示では名前そのままで出る)
LABELS: dict[str, str] = {
    "stt": "聞き取り",  # 声で話しかけたターンだけ(ADR 0125)。ターンの開始より前にかかった時間
    "search": "検索",
    "history": "履歴",
    "recall": "記憶",
    "affect": "内面",
    "knowledge": "手元の資料探し",
    "prompt": "送る文の完成",
    "llm_first": "LLM最初の字",
    "first_token": "画面に最初の字",
    "llm_done": "生成おわり",
    "save": "保存",
    "first_audio": "最初の声",
    "tts_first": "1文目の合成",
    "tts_total": "合成の合計",
    "audio_done": "声おわり",
    "total": "合計",
}


class TurnTimer:
    """1ターン分の時刻と所要を集める。時計は差し替えられる(テストで時間を進めるため)。"""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._t0 = clock()
        self.marks: dict[str, int] = {}
        self.spans: dict[str, int] = {}
        # 数字以外の手がかり(モデルが読み込み済みだったか、GPU に載っている割合 など)
        self.info: dict[str, Any] = {}

    @property
    def t0(self) -> float:
        """ターンの開始時刻(時計の値)。声の合成など、別の場所で同じ基準から測るのに使う。"""
        return self._t0

    def since_start(self) -> int:
        """開始から今までのミリ秒。"""
        return round((self._clock() - self._t0) * 1000)

    def mark(self, name: str) -> None:
        """今の時刻を name として残す。最初の1回だけ(「最初の文字」のように初回が知りたいため)。"""
        if name not in self.marks:
            self.marks[name] = self.since_start()

    @contextmanager
    def span(self, name: str) -> Iterator[None]:
        """with の中にかかった時間を name の所要に足す(同じ名前を何度測っても合計になる)。"""
        start = self._clock()
        try:
            yield
        finally:
            ms = round((self._clock() - start) * 1000)
            self.spans[name] = self.spans.get(name, 0) + ms

    def add_span(self, name: str, ms: int) -> None:
        """外で測った所要を足す(検索のように、もう測ってある時間を入れるため)。"""
        self.spans[name] = self.spans.get(name, 0) + ms

    def as_dict(self) -> dict[str, Any]:
        """観測ログ(turn_logs.timings)に JSON で入れる形。"""
        return {"marks": dict(self.marks), "spans": dict(self.spans), **self.info}


def summary_line(timings: dict[str, Any]) -> str:
    """コアのログに出す1行。例: 「記憶 120ms / 内面 3ms / LLM最初の字 2300ms(+1900) / ...」。

    LLM最初の字の後ろの (+N) は「送る文ができてから LLM が最初の字を返すまで」= LLM の待ち時間。
    ここが大きければ、モデルの読み込み直しか、送る文が長い(読む時間)か、GPU に載り切っていない。
    """
    marks: dict[str, int] = timings.get("marks") or {}
    spans: dict[str, int] = timings.get("spans") or {}
    parts: list[str] = []
    for key in ("stt", "search", "history", "recall", "affect", "save", "tts_first", "tts_total"):
        if key in spans:
            parts.append(f"{LABELS[key]} {spans[key]}ms")
    for key in ("prompt", "llm_first", "first_token", "llm_done", "first_audio", "audio_done"):
        if key not in marks:
            continue
        text = f"{LABELS[key]} @{marks[key]}ms"
        if key == "llm_first" and "prompt" in marks:
            text += f"(待ち {marks[key] - marks['prompt']}ms)"
        parts.append(text)
    if "loaded" in timings:
        loaded = timings["loaded"]
        parts.append("モデル読み込み済み" if loaded else "モデル未読み込み(読み込みから)")
    if timings.get("gpu_percent") is not None:
        parts.append(f"GPU {timings['gpu_percent']}%")
    return " / ".join(parts)
