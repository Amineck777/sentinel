"""記憶づくりの結果と検索の結果の形(dataclass)と、事実の分類。"""

from __future__ import annotations

from dataclasses import dataclass, field

from sentinel_core.emotion.judge import BreakAffect

# 事実の分類。記憶づくりの LLM にもこの中から選ばせる(それ以外は other に寄せる)
FACT_CATEGORIES = (
    "profile",  # 名前・年齢・住んでいる所など
    "preference",  # 好き・嫌い・苦手
    "plan",  # 予定
    "promise",  # 約束(エヴァとの約束も含む)
    "work",  # 仕事・学業
    "health",  # 体調・健康
    "relationship",  # 人間関係
    "habit",  # 習慣
    "other",
)


@dataclass
class NewEpisode:
    summary: str
    importance: float
    source_message_ids: list[str]


@dataclass
class NewFact:
    category: str
    content: str
    kind: str  # "fact"(本人が言った)/ "inference"(推測)
    confidence: float
    importance: float
    expires_at: str | None
    source_message_ids: list[str]
    # この事実が述べている「もの」の名前(NewEntity.name か別名)。グラフで事実 → ものの線にする
    about: list[str] = field(default_factory=list)
    # いつから正しいか(段階6。"YYYY" / "YYYY-MM" / "YYYY-MM-DD")。会話で言われたときだけ
    valid_from: str | None = None


@dataclass
class NewEntity:
    """会話に出てきた人物・組織・場所・概念・目標(記憶のグラフ 段階3)。"""

    name: str
    kind: str  # graph.ENTITY_KINDS のどれか
    aliases: list[str] = field(default_factory=list)


@dataclass
class Correction:
    fact_id: str  # 訂正される既存の事実の ID(DB の本物の ID)
    # "replace"(間違いだった・言い直した)/ "change"(前は正しかったが、状況が変わった。段階6)/
    # "forget"
    action: str
    new_content: str | None = None
    valid_from: str | None = None  # change のとき: いつから変わったか(分からなければ会話の日)


@dataclass
class Extraction:
    """記憶づくり1回分の結果(memory/extractor.py が作る)。"""

    episode: NewEpisode | None
    facts: list[NewFact] = field(default_factory=list)
    corrections: list[Correction] = field(default_factory=list)
    entities: list[NewEntity] = field(default_factory=list)
    # キャラの気持ちと関係の変化(疑似感情 PR4、emotion/judge.py)。キャラなし・読めなければ None
    affect: BreakAffect | None = None
    # 保存した出来事の ID(save_extraction が書き込む)。気持ち・関係の履歴を出来事につなぐため
    episode_id: str | None = None


@dataclass
class PendingMessage:
    """まだ記憶にしていない発言。rowid は「どこまで記憶にしたか」の目印に使う。"""

    rowid: int
    id: str
    role: str
    content: str
    created_at: str


@dataclass
class MemoryHit:
    """検索で見つかった記憶1件。score は小さいほど良い(FTS5 の bm25 の流儀)。"""

    item_type: str  # "fact" / "episode"
    item_id: str
    text: str
    score: float  # キーワード検索は bm25、意味の検索はコサイン距離(0 = 同じ向き、2 = 逆向き)


@dataclass
class Link:
    """記憶から出ている線1本と、その先の記憶(思い出すときに関係をたどるのに使う)。"""

    edge_id: str
    type: str  # mentions / similar_to / causes など
    origin: str  # extracted / inferred / confirmed など
    confidence: float
    other_id: str
    other_kind: str  # fact / episode / person など
    other_character_id: str | None
