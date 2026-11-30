"""関係の推測(記憶のグラフ 段階3の後半。設計書 §6「会話の区切り」)。

記憶(事実・出来事・もの)どうしの組を LLM に見せ、「原因になる」「発展する」などの関係が
あるかを判断させる。結果は「推測」(origin = inferred)の線として張る。

小さなモデル(gemma4 E4B)の推測は外れることがあるので:
- 意味の近い組だけを聞く(全部の組を聞くと件数の2乗で重くなり、関係ない組ほど外しやすい)
- 確かさは最大 0.7 にする(マスターが「合っている」と言うまでは、確かな線と区別する)
- マスターが「違う」と言った組は、線を「却下」として残し、二度と聞かない
- 関係が無い・分からない組は書かせない(無理に関係を作らせない)

ここは LLM への頼み方と、答えの読み方だけ。
どの組を聞くか・保存は scheduler.py と longterm/inference.py。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sentinel_core.llm.client import LLMClient

# LLM に選ばせる関係の種類(設計書 §5)。similar_to(距離で計算)・contradicts(夜の整理)・
# mentions / supersedes / precedes(確実に分かる線)は、ここでは作らない
RELATION_TYPES = ("causes", "part_of", "develops_into", "depends_on", "related_to")
# 向きの無い関係(どちらから張っても同じ)
UNDIRECTED = {"related_to"}
# 推測の確かさの上限(設計書 §3)。マスターが確かめると 1.0 になる
MAX_CONFIDENCE = 0.7
# 理由の文の長さの上限
MAX_REASON_CHARS = 100

KIND_NAME = {
    "fact": "事実",
    "episode": "出来事",
    "person": "人物",
    "org": "組織",
    "place": "場所",
    "concept": "概念",
    "goal": "目標",
}

INFERRER_SYSTEM = """あなたは記憶の整理係です。キャラクターは演じません。
記憶の組のそれぞれについて、2つの間にはっきりした関係があるかを判断し、JSON だけで答えてください。

関係の種類(type):
- causes: A が B の原因・きっかけになった
- part_of: A は B の一部・B に所属している
- develops_into: A が B へ発展した・進んだ(学習中 → 習得、計画 → 実行 など)
- depends_on: A は B を前提にしている・必要としている
- related_to: 上のどれでもないが、同じ話題として強く関係している

決まり:
- 関係が無い・分からない組は書かない(無理に関係を作らない)
- 同じことの言い換えは書かない
- from は向き。A → B なら "A"、B → A なら "B"
- confidence は 0〜1。会話の記録から確かに言えるときだけ高くする
- reason は、なぜそう言えるかを1文で

出力の形:
{"relations": [{"pair": 1, "type": "causes", "from": "A", "confidence": 0.6, "reason": "..."}]}
関係のある組が無ければ {"relations": []}
"""


@dataclass
class Pair:
    """聞く組。a は新しい記憶、b は意味の近い既存の記憶。"""

    a_id: str
    a_kind: str
    a_text: str
    b_id: str
    b_kind: str
    b_text: str
    distance: float


@dataclass
class Relation:
    """推測した関係1つ。src → dst の向き(related_to は向きなし)。"""

    src: str
    dst: str
    type: str
    confidence: float
    reason: str


class InferenceError(ValueError):
    """LLM の出力から関係を読み取れなかった。"""


def build_messages(pairs: Sequence[Pair]) -> list[dict[str, str]]:
    lines = []
    for i, p in enumerate(pairs, start=1):
        lines.append(
            f"[{i}] A: ({KIND_NAME.get(p.a_kind, p.a_kind)}) {p.a_text}\n"
            f"    B: ({KIND_NAME.get(p.b_kind, p.b_kind)}) {p.b_text}"
        )
    user = "## 記憶の組\n" + "\n".join(lines)
    return [{"role": "system", "content": INFERRER_SYSTEM}, {"role": "user", "content": user}]


async def infer(llm: LLMClient, pairs: Sequence[Pair], model: str | None) -> list[Relation]:
    """組を LLM に見せて、関係を推測させる。読み取れなければ InferenceError。"""
    if not pairs:
        return []
    messages = build_messages(pairs)
    complete_json = getattr(llm, "complete_json", None)
    if complete_json is not None:
        text = await complete_json(messages, model=model)
    else:
        text = "".join([d async for d in llm.stream_chat(messages, model=model)])
    return parse(text, pairs)


def parse(text: str, pairs: Sequence[Pair]) -> list[Relation]:
    """LLM の出力を Relation の並びにする。使えない項目は黙って捨てる。"""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise InferenceError(f"JSON が見つかりません: {text[:80]!r}")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as e:
        raise InferenceError(f"JSON として読めません: {e}") from e
    items = data.get("relations") if isinstance(data, dict) else None
    out: list[Relation] = []
    seen: set[int] = set()
    for x in items if isinstance(items, list) else []:
        rel = _relation(x, pairs)
        if rel is not None and rel[0] not in seen:  # 同じ組への2つ目の答えは捨てる
            seen.add(rel[0])
            out.append(rel[1])
    return out


def _relation(value: Any, pairs: Sequence[Pair]) -> tuple[int, Relation] | None:
    if not isinstance(value, dict):
        return None
    n = value.get("pair")
    kind = value.get("type")
    if not isinstance(n, int) or not 1 <= n <= len(pairs) or kind not in RELATION_TYPES:
        return None
    p = pairs[n - 1]
    src, dst = (p.b_id, p.a_id) if value.get("from") == "B" else (p.a_id, p.b_id)
    try:
        conf = float(value.get("confidence", 0.5))
    except (TypeError, ValueError):
        conf = 0.5
    reason = str(value.get("reason") or "").strip()[:MAX_REASON_CHARS]
    return n, Relation(
        src=src,
        dst=dst,
        type=str(kind),
        confidence=round(min(MAX_CONFIDENCE, max(0.0, conf)), 3),
        reason=reason or "AI の推測",
    )
