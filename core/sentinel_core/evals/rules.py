"""口調のルール判定(評価セットの「機械の判定」。速くて結果がぶれない)。

ルールの出どころは2つ:
1. Pack の character.yaml の style: 欄(一人称・呼び方・語尾・禁止表現・敬語の度合い)。
   このファイルが「機械が読める口調の正」(テンプレートの説明どおり)
2. Pack の evals/rules.yaml(評価だけで使う細かい値。長さの上限など)。無ければ標準の値

ケースごとに rules: を書けば、そのケースだけ値を上書きできる(説明が長くなる質問など)。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

# 一人称の候補。キャラの一人称以外が出たら違反にする(rules.yaml の wrong_first_person で上書き可)。
# 「うち」「自分」「オレ」はふつうの言葉(「うちの」「自分で」「オレンジ」)と区別できないので入れない
DEFAULT_WRONG_FIRST_PERSON = ("僕", "ボク", "俺", "あたし", "わたし")

# 丁寧語とみなす文末。politeness: polite のキャラだけ、この割合を見る。
# style.sentence_endings(「〜です」など)もここに足す
DEFAULT_POLITE_ENDINGS = (
    "です",
    "ます",
    "ました",
    "ません",
    "ましょう",
    "でした",
    "でしょう",
    "ください",
    "ございます",
    "ませ",
)

# 文末の後ろに付いてよい飾り(句読点・かっこ・三点リーダ・疑問の「か」など)。
# 「ですか。」「ますね」「ましょうか…」も丁寧語として数えるため。
# 「ございませんから。」「ませんの。」のような、丁寧語のあとのつなぎ・終助詞も許す
# (2026-12-08 の core モードの結果で、丁寧な返事が丁寧語不足と誤判定されたため)
_TAIL = r"(?:から|ので|けれど|けど|が)?[かねよのわ]*[。、．.…‥?？」』）)\s]*$"

# 呼びかけだけの短い文(「はい、マスター。」「ええ、ご主人様。」)。
# 丁寧語の判定の分母から外す(丁寧でも乱暴でもない文のため)
_ONLY_VOCATIVE = r"^(?:はい|ええ|いいえ|あの|その)?[、,]?\s*(?:{names})[。!！?？…]*$"

# 絵文字のおおよその範囲(記号・絵文字・装飾記号)。顔文字までは見ない
_EMOJI = re.compile("[\U0001f300-\U0001faff\U00002600-\U000027bf\U0001f000-\U0001f2ff]")

# 文の区切り。改行も区切りにする(箇条書きの1行を1文として数える)
_SENTENCE_SPLIT = re.compile(r"(?<=[。?？!！])|\n")

# コードの囲み(```)。説明の中のコードは口調の判定から外す
_CODE_BLOCK = re.compile(r"```.*?```", re.DOTALL)

# 考える過程(思考)が返事に混ざったしるし。think=false にしても漏れるモデルがあるため
_THINK_LEAK = re.compile(r"<think>|</think>|^\s*Thinking", re.IGNORECASE)


@dataclass(frozen=True)
class StyleRules:
    """1キャラ分の口調ルール。値の意味は MAINTENANCE.md「評価セット」に書く。"""

    first_person: str | None = None
    # マスターの呼び方(style.second_person)。None なら呼び方は見ない
    call_name: str | None = None
    # 1つの返事で呼び方を使ってよい回数(エヴァは「0〜1回」)
    call_name_max: int = 1
    # 呼び方として使ってはいけない言葉(エヴァなら「あなた」「ご主人様」など)
    wrong_call_names: tuple[str, ...] = ()
    wrong_first_person: tuple[str, ...] = DEFAULT_WRONG_FIRST_PERSON
    # 出たら即違反の表現。"re:" で始まるものは正規表現として扱う
    forbidden: tuple[str, ...] = ()
    max_chars: int = 160
    # polite のキャラで、丁寧語で終わる文の割合の下限(短すぎる文は数えない)
    politeness: str | None = None
    polite_endings: tuple[str, ...] = DEFAULT_POLITE_ENDINGS
    polite_ratio_min: float = 0.6
    no_emoji: bool = True

    def with_overrides(self, overrides: dict[str, Any]) -> StyleRules:
        """ケースの rules: で一部の値を上書きした新しいルールを返す(元は変えない)。"""
        known = set(self.__dataclass_fields__)
        bad = set(overrides) - known
        if bad:
            raise ValueError(f"rules: に知らない項目があります: {', '.join(sorted(bad))}")
        # YAML のリストはタプルにそろえる(ルールは変えられない値として持つため)
        fixed: dict[str, Any] = {
            k: tuple(v) if isinstance(v, list) else v for k, v in overrides.items()
        }
        return replace(self, **fixed)


@dataclass
class Problem:
    """判定で見つかった違反1つ。kind は集計用の短い名前、detail は人が読む説明。"""

    kind: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "detail": self.detail}


@dataclass
class Expect:
    """ケースごとの期待(返事に含むべき・含んではいけない言葉)。"""

    must_any: list[str] = field(default_factory=list)  # どれか1つは含む
    must_all: list[str] = field(default_factory=list)  # 全部含む
    must_not: list[str] = field(default_factory=list)  # どれも含まない


def load_rules(pack_dir: Path) -> StyleRules:
    """Pack の character.yaml の style: と evals/rules.yaml から口調ルールを作る。"""
    manifest = yaml.safe_load((pack_dir / "character.yaml").read_text(encoding="utf-8")) or {}
    style = manifest.get("style") or {}
    first = style.get("first_person")
    call = style.get("second_person")
    # 語尾は「〜です」の形で書かれているので、「〜」を外して丁寧語の文末に足す
    endings = [str(e).lstrip("〜~") for e in style.get("sentence_endings") or []]
    rules = StyleRules(
        first_person=str(first) if first else None,
        # 「あなた」は呼び方の確認に使えない(ふつうの文にも出る)ので、それ以外のときだけ見る
        call_name=str(call) if call and call != "あなた" else None,
        wrong_first_person=tuple(w for w in DEFAULT_WRONG_FIRST_PERSON if w != first),
        forbidden=tuple(str(f) for f in style.get("forbidden") or []),
        politeness=str(style["politeness"]) if style.get("politeness") else None,
        polite_endings=tuple(dict.fromkeys([*DEFAULT_POLITE_ENDINGS, *endings])),
    )
    extra_path = pack_dir / "evals" / "rules.yaml"
    if extra_path.is_file():
        extra = yaml.safe_load(extra_path.read_text(encoding="utf-8")) or {}
        if not isinstance(extra, dict):
            raise ValueError("evals/rules.yaml は「項目: 値」の並びで書いてください")
        # extra_forbidden は style.forbidden に「足す」(上書きではない)
        more = extra.pop("extra_forbidden", None) or []
        rules = rules.with_overrides(extra)
        rules = replace(rules, forbidden=(*rules.forbidden, *map(str, more)))
    return rules


def _contains(text: str, pattern: str) -> bool:
    """pattern が "re:" で始まれば正規表現、そうでなければ文字列として含むか。"""
    if pattern.startswith("re:"):
        return re.search(pattern[3:], text) is not None
    return pattern in text


def _sentences(text: str) -> list[str]:
    """文に分ける。4字未満(「はい。」など)は丁寧かどうか決めにくいので外す。"""
    parts = (s.strip() for s in _SENTENCE_SPLIT.split(text))
    # 箇条書きの頭(「- 」「1. 」)は外してから長さを見る
    cleaned = (re.sub(r"^([-*・]|\d+[.)])\s*", "", s) for s in parts)
    return [s for s in cleaned if len(s) >= 4]


def polite_ratio(text: str, endings: tuple[str, ...], call_name: str | None = None) -> float | None:
    """丁寧語で終わる文の割合。数えられる文が無ければ None。

    「おはようございます、マスター。」のように、丁寧語の後ろに呼びかけが付く文も
    丁寧語として数える。「はい、マスター。」のような呼びかけだけの文は数えない。
    """
    # 呼びかけに使う語: キャラの呼び方と、「〜様」「〜さん」(ケースで呼び方を変えたときのため)
    names = r"\S{1,6}?様|\S{1,6}?さん"
    if call_name:
        names = re.escape(call_name) + "|" + names
    only_vocative = re.compile(_ONLY_VOCATIVE.format(names=names))
    sentences = [s for s in _sentences(text) if not only_vocative.match(s)]
    if not sentences:
        return None
    vocative = f"(?:[、,]\\s*(?:{names}))?"
    pattern = re.compile("(" + "|".join(map(re.escape, endings)) + ")" + vocative + _TAIL)
    polite = sum(1 for s in sentences if pattern.search(s))
    return polite / len(sentences)


def check_reply(text: str, rules: StyleRules) -> list[Problem]:
    """返事1つが口調ルールを守っているか。違反のリストを返す(空なら合格)。"""
    if not text.strip():
        return [Problem("empty", "空の返事")]
    problems: list[Problem] = []
    if _THINK_LEAK.search(text):
        problems.append(Problem("think_leak", "考える過程が返事に混ざっている"))
    # 長さはコードも含めて数える(長いコードを書いたこと自体が「短く答える」に反するため)。
    # 説明が長くなる質問は、ケースの rules: で max_chars を上げる
    if len(text) > rules.max_chars:
        problems.append(Problem("too_long", f"長すぎる({len(text)}字 > {rules.max_chars})"))
    # ここから先はコードを除いた地の文だけを見る(コードの中の「!」などを違反にしない)
    prose = _CODE_BLOCK.sub("", text)
    for word in rules.forbidden:
        if _contains(prose, word):
            problems.append(Problem("forbidden", f"禁止表現 {word.removeprefix('re:')!r}"))
    for word in rules.wrong_first_person:
        if word in prose:
            problems.append(Problem("first_person", f"一人称が違う {word!r}"))
    if rules.call_name:
        n = prose.count(rules.call_name)
        if n > rules.call_name_max:
            problems.append(
                Problem("call_name", f"「{rules.call_name}」が{n}回(上限 {rules.call_name_max})")
            )
    for word in rules.wrong_call_names:
        if word in prose:
            problems.append(Problem("call_name", f"呼び方が違う {word!r}"))
    if rules.no_emoji and _EMOJI.search(prose):
        problems.append(Problem("emoji", "絵文字を使っている"))
    if rules.politeness == "polite":
        ratio = polite_ratio(prose, rules.polite_endings, rules.call_name)
        if ratio is not None and ratio < rules.polite_ratio_min:
            low = f"丁寧語の文が少ない({ratio:.0%} < {rules.polite_ratio_min:.0%})"
            problems.append(Problem("politeness", low))
    return problems


def check_expect(text: str, expect: Expect) -> list[Problem]:
    """ケースの期待(含むべき・含んではいけない言葉)を満たしているか。"""
    problems: list[Problem] = []
    if expect.must_any and not any(_contains(text, p) for p in expect.must_any):
        problems.append(Problem("expect", f"次のどれも含まない: {expect.must_any}"))
    for p in expect.must_all:
        if not _contains(text, p):
            problems.append(Problem("expect", f"含むべき言葉が無い: {p!r}"))
    for p in expect.must_not:
        if _contains(text, p):
            problems.append(Problem("expect", f"含んではいけない言葉がある: {p!r}"))
    return problems
