"""音楽の操作が、この Windows で動くかを確かめる(ADR 0133)。アプリもコアも起動しなくてよい。

使い方:
    core\\.venv\\Scripts\\python.exe scripts\\check_music.py          今鳴っている曲を出す
    core\\.venv\\Scripts\\python.exe scripts\\check_music.py 次の曲    操作する(再生 / 一時停止 / 次の曲 / 前の曲)

CI(Windows)でも引数なしで動かし、部品が読み込めて Windows に問い合わせられることを確かめる。
"""

from __future__ import annotations

import asyncio
import sys

from sentinel_core.tools.base import ToolContext
from sentinel_core.tools.music import ACTIONS, ControlTool, NowPlayingTool, WindowsMedia


async def main() -> int:
    # Windows の CI ではパイプ出力が cp1252 になり、日本語の print で落ちるため UTF-8 に揃える
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    if sys.platform != "win32":
        print("Windows でだけ使えます")
        return 1
    player = WindowsMedia()
    word = sys.argv[1] if len(sys.argv) > 1 else ""
    if word and word not in ACTIONS:
        print("操作は " + " / ".join(ACTIONS) + " のどれかです")
        return 1
    if word:
        result = await ControlTool(player).run({"action": word}, ToolContext())
    else:
        result = await NowPlayingTool(player).run({}, ToolContext())
    if not result.ok:
        print(f"できませんでした: {result.error}")
        return 1
    for name, value in result.data.items():
        print(f"{name}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
