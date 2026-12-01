"""触れ合いのセリフ(キャラ Pack の persona/touch.yaml)。

アバターの体に触れたとき、部位 × 押し方 × 段階(連打)× 今の気持ちで、セリフを1つ選ぶ。
セリフは LLM を通さないので、すぐ出せる(ときどき LLM の一言を重ねるのは PR3)。

touch.yaml の書き方(どの欄も省略できる。書かなかった所は下の DEFAULT_LINES を使う):

    tap:            # タッチ(つつく)。部位ごとにセリフの並び
      head: ["はい、マスター。お呼びでしょうか"]
      chest: [...]
    stroke:         # 撫で(頭・髪)
      head: [...]
    hold:           # 長押し(頭・髪。手を置いたまま)
      head: [...]
    wake: [...]     # 居眠り中に撫でで起こされたとき
    ticklish: [...] # 何度もつつかれた(連打の2段目)
    enough: [...]   # さらにつつかれた(連打の3段目。このあとしばらく黙る)
    mood:           # 今の気持ちで差し替える(あれば部位のセリフより優先)
      sulky: [...]  # 拗ね・苛立ちがあるとき(どの部位でも)
      lonely: [...] # 寂しさがあるときに撫でられた
    refuse_parts: [] # 断る部位(書いた部位は refusal のセリフになる)。エヴァは無し
    refusal: [...]

部位の名前は app/src/features/avatar/touchParts.ts の TouchPart と同じ。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# 部位(フロントの touchParts.ts の TouchPart と同じ並び)
PARTS = (
    "head",
    "hair",
    "face",
    "shoulder",
    "arm",
    "hand",
    "chest",
    "belly",
    "hip",
    "leg",
    "body",
)
# 押し方(フロントの touchReactions.ts の TouchGesture と同じ)
GESTURES = ("tap", "stroke", "hold")
# 気持ちで差し替える組の名前
MOODS = ("sulky", "lonely")
# 1つのセリフの長さの上限(吹き出しに収まるように)
MAX_LINE_CHARS = 60

# touch.yaml の場所(Pack のフォルダからの相対パス)
TOUCH_FILE = "persona/touch.yaml"


@dataclass(frozen=True)
class TouchLines:
    """1キャラ分の触れ合いのセリフ。"""

    by_gesture: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    wake: list[str] = field(default_factory=list)
    ticklish: list[str] = field(default_factory=list)
    enough: list[str] = field(default_factory=list)
    mood: dict[str, list[str]] = field(default_factory=dict)
    refuse_parts: frozenset[str] = frozenset()
    refusal: list[str] = field(default_factory=list)

    def for_part(self, gesture: str, part: str) -> list[str]:
        """部位 × 押し方のセリフ。その部位が無ければ「体(body)」のセリフ。"""
        table = self.by_gesture.get(gesture, {})
        return table.get(part) or table.get("body") or []


# Pack に touch.yaml が無いとき・書いていない欄に使う、キャラを選ばない控えめな文
DEFAULT_LINES = TouchLines(
    by_gesture={
        "tap": {
            "head": ["はい、なんでしょう?"],
            "hair": ["髪、気になりますか?"],
            "face": ["わっ……ほっぺですか?"],
            "hand": ["手、ですね。ふふ"],
            "body": ["はい?"],
            "chest": ["ひゃっ……急にびっくりしました"],
            "belly": ["わっ、くすぐったいです"],
            "hip": ["ひゃっ……!"],
            "leg": ["わっ、足ですか?"],
        },
        "stroke": {
            "head": ["……えへへ、ありがとうございます"],
            "hair": ["髪、撫でてくれるんですね"],
        },
        "hold": {"head": ["……あったかいです"], "hair": ["……あったかいです"]},
    },
    wake=["ん……あ、寝てしまっていました"],
    ticklish=["く、くすぐったいです"],
    enough=["もう、そのくらいにしてください"],
    mood={"sulky": ["……なんですか"], "lonely": ["……もう少しだけ、このままで"]},
)


def _str_list(value: Any, where: str) -> list[str]:
    """1つの文、または文の並びを、空でない文の並びにする。"""
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise ValueError(f"touch.yaml の {where} は文の並び([...])で書いてください")
    out = [str(v).strip() for v in value if str(v).strip()]
    for line in out:
        if len(line) > MAX_LINE_CHARS:
            raise ValueError(
                f"touch.yaml の {where} の文が長すぎます({MAX_LINE_CHARS} 文字まで): {line[:20]}…"
            )
    return out


def _part_table(value: Any, where: str) -> dict[str, list[str]]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"touch.yaml の {where} は「部位: [文, ...]」の並びで書いてください")
    table: dict[str, list[str]] = {}
    for part, lines in value.items():
        if part not in PARTS:
            raise ValueError(f"touch.yaml の {where} に知らない部位があります: {part!r}")
        table[str(part)] = _str_list(lines, f"{where}.{part}")
    return table


def parse_touch_lines(data: Any) -> TouchLines:
    """touch.yaml の中身(辞書)を読む。書き間違いは ValueError(不正 Pack として理由を出す)。"""
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValueError("touch.yaml は tap: / stroke: などの欄で書いてください")
    mood = data.get("mood") or {}
    if not isinstance(mood, dict):
        raise ValueError("touch.yaml の mood は「sulky: [...]」のように書いてください")
    for name in mood:
        if name not in MOODS:
            raise ValueError(f"touch.yaml の mood に知らない名前があります: {name!r}")
    refuse = _str_list(data.get("refuse_parts"), "refuse_parts")
    for part in refuse:
        if part not in PARTS:
            raise ValueError(f"touch.yaml の refuse_parts に知らない部位があります: {part!r}")
    return TouchLines(
        by_gesture={g: _part_table(data.get(g), g) for g in GESTURES},
        wake=_str_list(data.get("wake"), "wake"),
        ticklish=_str_list(data.get("ticklish"), "ticklish"),
        enough=_str_list(data.get("enough"), "enough"),
        mood={str(k): _str_list(v, f"mood.{k}") for k, v in mood.items()},
        refuse_parts=frozenset(refuse),
        refusal=_str_list(data.get("refusal"), "refusal"),
    )


def load_touch_lines(root: Path) -> TouchLines | None:
    """Pack の persona/touch.yaml を読む。ファイルが無ければ None(汎用の文を使う)。"""
    path = root / TOUCH_FILE
    if not path.is_file():
        return None
    return parse_touch_lines(yaml.safe_load(path.read_text(encoding="utf-8")))
