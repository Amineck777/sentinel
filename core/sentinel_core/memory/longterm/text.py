"""文の扱い: キーワード検索の検索語(3文字の窓)、ほぼ同じ文かの判定、ものの埋め込みに使う文。"""

from __future__ import annotations

import re
import sqlite3

from sentinel_core.memory import graph

# 区切りとみなす文字(空白・句読点・記号)。この間の「かたまり」から検索語を作る
# (長音の「ー」は「コーヒー」のように語の中に出るので区切りにしない)
_SPLIT = re.compile(r"[\s、。,.!?！？「」『』()（）\[\]【】・:：;；\"'〜~]+")


# 漢字だけ・カタカナだけの並び。2文字の語(「仕事」「映画」「ゲーム」の一部など)を拾うため
_KANJI_OR_KATAKANA_RUN = re.compile(r"[\u4e00-\u9fff々]+|[\u30a1-\u30fa\u30fc]+")


# 3文字の窓をいくつまで使うか(長い発言で検索式が巨大にならないように)
MAX_TRIGRAMS = 64


# 似ているとみなす、3文字の窓の重なりの割合(Jaccard 係数)。高めにして「ほぼ同じ文」だけを拾う。
# 低くすると、短い文で別の事実まで同じと見てしまう(「猫を飼っている」と「犬を飼っている」は 0.67)。
# 別の事実を捨てるより、重複が残る方がまし(重複は画面で消せる。言い換えの重複は PR3 の意味の検索で)
SIMILAR_THRESHOLD = 0.8


# 比べる前に外す、どの事実にも付く言葉と記号
_FACT_NOISE = re.compile(r"マスターは|マスターが|[\s、。,.!?！？「」]")


def is_similar(a: str, b: str) -> bool:
    """2つの事実がほぼ同じ内容か(3文字の窓がどれだけ重なるかで見る)。"""
    ga, gb = _grams(_FACT_NOISE.sub("", a)), _grams(_FACT_NOISE.sub("", b))
    if not ga or not gb:
        return _FACT_NOISE.sub("", a) == _FACT_NOISE.sub("", b)
    return len(ga & gb) / len(ga | gb) >= SIMILAR_THRESHOLD


_ENTITY_KIND_NAME = {
    "person": "人物",
    "org": "組織",
    "place": "場所",
    "concept": "概念",
    "goal": "目標",
}


def entity_text(c: sqlite3.Connection, node_id: str, kind: str, label: str) -> str:
    """ものの埋め込みに使う文。「人物: 田中さん(別名: 田中部長)」の形。"""
    aliases = graph.aliases_of(c, node_id)
    text = f"{_ENTITY_KIND_NAME.get(kind, kind)}: {label}"
    return text + (f"(別名: {'、'.join(aliases)})" if aliases else "")


def _grams(text: str) -> set[str]:
    return {text[i : i + 3] for i in range(len(text) - 2)}


# どの話にも出てくる、時を表す言葉。これで探すと「今日は〜」と書いた記憶が何でも当たる
_COMMON_WORDS = re.compile(r"今日|明日|昨日|今朝|今夜|今度|最近|今週|来週|先週|週末|時間|何時")
_HIRAGANA_ONLY = re.compile(r"[\u3041-\u309fー]+")


def topic_terms(query: str) -> tuple[list[str], list[str]]:
    """query_terms から、話題を表さない検索語を除いたもの。

    - 時を表す言葉は、探す前に取り除く
    - ひらがなだけの3文字(「しよう」「かった」「ってき」)は、ほとんどが言い回しなので使わない。
      ひらがなの名前(「りんご」など)も外れるが、そちらは意味の検索で拾える
    """
    trigrams, short = query_terms(_COMMON_WORDS.sub(" ", query))
    return [t for t in trigrams if not _HIRAGANA_ONLY.fullmatch(t)], [
        w for w in short if not _HIRAGANA_ONLY.fullmatch(w)
    ]


def query_terms(query: str) -> tuple[list[str], list[str]]:
    """検索語を作る。(3文字の窓の一覧, 2文字のかたまりの一覧)。

    日本語は単語の区切りが無いので、かたまりを3文字ずつずらして切り出す(trigram)。
    例: 「コーヒーが苦手」→「コーヒ」「ーヒー」「ヒーが」…
    """
    trigrams: list[str] = []
    short: list[str] = []
    for chunk in _SPLIT.split(query):
        if len(chunk) >= 3:
            for i in range(len(chunk) - 2):
                gram = chunk[i : i + 3]
                if gram not in trigrams:
                    trigrams.append(gram)
        elif len(chunk) == 2 and chunk not in short:
            short.append(chunk)
        # 文の中の2文字の漢字語・カタカナ語(「仕事の話」の「仕事」)も LIKE で探す。
        # 「仕事の」「事の話」の3文字窓だけでは「仕事が忙しい」に一致しないため
        for run in _KANJI_OR_KATAKANA_RUN.findall(chunk):
            if len(run) == 2 and run not in short:
                short.append(run)
    return trigrams[:MAX_TRIGRAMS], short
