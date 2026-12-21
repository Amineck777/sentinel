"""振り返りで LLM を呼ぶ小さな手伝い(ADR 0129)。

- reply: 人格として返事を作る(小テスト・書き直し)。感情タグと仕草タグは文字から取り除く
- ask_json: JSON で答えさせる(審査・振り返り)。complete_json が無い LLM(テストの偽物)は
  stream_chat の答えをつなげて使う(記憶の整理係と同じやり方)

どちらも時間を区切る。間に合わなければ asyncio.TimeoutError(呼ぶ側でその件だけ諦める)。
"""

from __future__ import annotations

import asyncio
from typing import Any

from sentinel_core.expression import GestureTag, Tag, TagFilter
from sentinel_core.llm.client import LLMClient, Message


async def reply(llm: LLMClient, messages: list[Message], model: str | None, timeout: float) -> str:
    """messages への返事の文(タグを除く)。"""

    async def collect() -> str:
        tags = TagFilter()
        out: list[str] = []
        async for delta in llm.stream_chat(messages, model=model):
            for item in tags.feed(delta):
                if not isinstance(item, (Tag, GestureTag)):
                    out.append(item)
        out.append(tags.flush())
        return "".join(out).strip()

    return await asyncio.wait_for(collect(), timeout)


async def ask_json(
    llm: LLMClient, messages: list[Message], model: str | None, timeout: float
) -> str:
    """JSON で答えさせた文(読むのは呼ぶ側。llm/json_reply.py の json_object を使う)。"""
    complete_json: Any = getattr(llm, "complete_json", None)
    if complete_json is not None:
        return str(await asyncio.wait_for(complete_json(messages, model=model), timeout))

    async def collect() -> str:
        return "".join([d async for d in llm.stream_chat(messages, model=model)])

    return await asyncio.wait_for(collect(), timeout)
