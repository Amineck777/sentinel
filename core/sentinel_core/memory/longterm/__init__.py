"""長期記憶(出来事と事実)の読み書き(ADR 0116 の PR2)。

表の形は store.py の版5。ここは「記憶づくりの結果を保存する」「探す」「一覧する」を受け持つ。
原文(messages)は読むだけで、書き換えない(原文は消さない一次記録。ADR 0105)。

保存の決まり:
- 1回の記憶づくり(1つの会話のまとまり)の結果は、1トランザクションでまとめて書く。
  途中で失敗・中断しても、半端な記憶が残らない
- 事実の訂正は上書きしない。古い方を superseded にして、新しい方を superseded_by で指す
- キーワード検索の索引(memory_fts)は、出来事・事実を書くのと同じトランザクションで足す
- 出来事・事実を書くときは、記憶のグラフの係(memory/graph/)の tracked を通す。
  グラフのノードを同じトランザクションでそろえ、変更の記録(取り消しに使う)も残すため

ファイルの分け方(外からは今までどおり `from sentinel_core.memory.longterm import X` で使う):
- models.py: 記憶づくりの結果と検索結果の形
- vectors.py: ベクトルと距離 / text.py: 検索語と似た文の判定
- base.py: 接続(StoreBase)。下の Mixin はすべてこれを親にする
- jobs.py / saving.py / reading.py / semantic.py / inference.py / keywords.py:
  LongTermStore の一部(Mixin)。この __init__.py で1つのクラスにまとめる
"""

from __future__ import annotations

from sentinel_core.memory.longterm.inference import InferenceMixin
from sentinel_core.memory.longterm.jobs import JobsMixin
from sentinel_core.memory.longterm.keywords import KeywordsMixin
from sentinel_core.memory.longterm.models import (
    FACT_CATEGORIES,
    Correction,
    Extraction,
    Link,
    MemoryHit,
    NewEntity,
    NewEpisode,
    NewFact,
    PendingMessage,
)
from sentinel_core.memory.longterm.reading import ReadingMixin
from sentinel_core.memory.longterm.saving import SavingMixin
from sentinel_core.memory.longterm.semantic import SemanticMixin
from sentinel_core.memory.longterm.text import (
    MAX_TRIGRAMS,
    SIMILAR_THRESHOLD,
    entity_text,
    is_similar,
    query_terms,
    topic_terms,
)
from sentinel_core.memory.longterm.vectors import cosine_distance, pack_vector, unpack_vector

__all__ = [
    "Correction",
    "Extraction",
    "FACT_CATEGORIES",
    "Link",
    "LongTermStore",
    "MAX_TRIGRAMS",
    "MemoryHit",
    "NewEntity",
    "NewEpisode",
    "NewFact",
    "PendingMessage",
    "SIMILAR_THRESHOLD",
    "cosine_distance",
    "entity_text",
    "is_similar",
    "pack_vector",
    "query_terms",
    "topic_terms",
    "unpack_vector",
]


class LongTermStore(
    JobsMixin, SavingMixin, ReadingMixin, SemanticMixin, InferenceMixin, KeywordsMixin
):
    """長期記憶(出来事・事実・もの)の読み書き。中身は Mixin ごとのファイルにある。"""
