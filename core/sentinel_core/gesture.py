"""返答の文ごとに、アバターの仕草(お辞儀・うなずきなど)を選ぶ(ADR 0121 PR4)。

表情(expression.py)と同じく、2 つの手がかりから決める:

1. 仕草タグ: モデルが `[bow]` のように書いたら、その次の文で従う。タグは画面にも声にも出さない。
   表情のタグと違って「次のタグまで続く」ことはなく、1 つの文にだけ付く
2. 言葉からの推測: 「おかえりなさいませ」でお辞儀、「こちら」で手で示す、のように
   文の言葉から控えめに選ぶ。見つからなければ仕草なし(組んだ手のまま)

ここでは「この文に合う仕草はこれ、出どころはタグか推測か」だけを決める。
実際に出すか(1 ターンの上限・間隔・量の設定で間引く)はアバター窓の門番(motion/gestures.ts の
GestureGate)が決める。こうすると歯車の「仕草の量」をコアへ渡さずに済む。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

# 画面(アバター)とやりとりする仕草の名前。動きそのものはアバター窓の motion/gestures.ts が持つ
GESTURES = ("bow", "nod", "tilt", "hand_chest", "hand_mouth", "think", "present", "wave")
# タグの書き間違いの受け皿。感情の名前(expression.py の EMOTIONS と別名)とぶつけないこと
_ALIASES = {
    "chest": "hand_chest",
    "mouth": "hand_mouth",
    "thinking": "think",
    "point": "present",
    "bye": "wave",
    "ojigi": "bow",
}

# 言葉からの推測の手がかり。上の仕草から順に調べ、最初に当たったものを採る(並び = 優先度)。
# 書き方: 「^言葉」は文の頭だけ、「言葉$」は文の終わりだけ、それ以外は文のどこでも。
# 挨拶・謝罪を文の頭だけにするのは、文の途中の「申し訳」でお辞儀しないため(設計書)
DEFAULT_CUES: dict[str, tuple[str, ...]] = {
    # 見送り・おやすみは文のどこでも(「では、いってらっしゃいませ」)
    "wave": ("いってらっしゃいませ", "行ってらっしゃいませ", "おやすみなさいませ"),
    "bow": (
        "^おはようございます",
        "^おかえりなさい",
        "^お帰りなさい",
        "^申し訳",
        "かしこまりました",  # 「はい、かしこまりました」も拾うので、うなずきより先に調べる
    ),
    # 「そうですね…」は考える。「そうですね、」はうなずき(下の nod)
    "think": ("^そうですね…", "^そうですね...", "^ええと", "^えっと", "^うーん", "少々お待ち"),
    # 「そうですか。」は相づちなので、「ですか」は ？ が付いた問いかけだけ
    "tilt": ("でしょうか$", "ですか？", "ですか?", "ますか？", "ますか?"),
    "hand_chest": ("お任せください", "安心しました", "嬉しい", "うれしい"),
    "hand_mouth": ("^ふふ", "^まあ"),
    "present": ("^こちら", "^例えば", "^たとえば", "^どうぞ"),
    "nod": ("^はい、", "^はい。", "^はい!", "^はい！", "^そうですね", "^承知"),
}

# 文の頭・終わりを見るときに飛ばす記号(「『こちらです』」や「そうなのですか？」の ？ など)
_HEAD_SKIP = " 　「『(（\"'"
_TAIL_SKIP = " 　。．.！!？?…」』)）\"'~〜♪"

# ask_llm_for_tags(config の motion.)がオンのときだけ、システムプロンプトの最後に足す一文。
# 小さいモデルは作法が増えると口調が崩れやすいので、既定はオフ(評価セットで確かめてからオンにする)
GESTURE_TAG_NOTE = (
    "# 仕草(任意)\n"
    "文の頭に " + " ".join(f"[{g}]" for g in GESTURES) + " のどれかを書くと、"
    "その文を話すときにその仕草をします。合う文にだけ、1 回の返事で多くても 2 つまで。"
    "括弧の中は英語の名前のまま書き、仕草について文章では説明しないこと。"
)


def normalize(name: str) -> str | None:
    """タグの中身を仕草の名前にする。知らない名前なら None(タグとして扱わない)。"""
    key = name.strip().lower()
    key = _ALIASES.get(key, key)
    return key if key in GESTURES else None


@dataclass(frozen=True)
class Guess:
    """言葉からの推測の結果。cue はどの手がかりで選んだか(ログで見直すため)。"""

    gesture: str
    cue: str


class GestureGuesser:
    """文の言葉から仕草を推測する係。

    キャラごとに手がかりと使う仕草を変えられる(Pack の motion:)。
    """

    def __init__(
        self,
        cues: Mapping[str, Iterable[str]] | None = None,
        allowed: Iterable[str] | None = None,
    ) -> None:
        merged: dict[str, tuple[str, ...]] = dict(DEFAULT_CUES)
        for name, words in (cues or {}).items():
            merged[name] = tuple(words)  # 書いた仕草は、標準の手がかりを丸ごと置き換える
        allow = set(allowed) if allowed is not None else set(GESTURES)
        # 優先度は DEFAULT_CUES の並び(全仕草が載っている)。Pack の仕草名は検証済み
        self._cues = [(g, merged[g]) for g in DEFAULT_CUES if g in allow and merged.get(g)]
        self.allowed = frozenset(allow)

    def guess(self, sentence: str) -> Guess | None:
        head = sentence.lstrip(_HEAD_SKIP)
        tail = sentence.rstrip(_TAIL_SKIP)
        for gesture, cues in self._cues:
            for cue in cues:
                if _matches(cue, sentence, head, tail):
                    return Guess(gesture, cue)
        return None


def _matches(cue: str, sentence: str, head: str, tail: str) -> bool:
    if cue.startswith("^"):
        return head.startswith(cue[1:])
    if cue.endswith("$"):
        return tail.endswith(cue[:-1])
    return cue in sentence


def guesser_from(motion: Mapping[str, Any] | None) -> GestureGuesser:
    """Pack の character.yaml の motion: 欄から推測係を作る。書き間違いは ValueError(不正 Pack)。

    例:
        motion:
          gestures: [bow, nod, tilt, hand_chest]   # 使う仕草(書かなければ全部)
          cues:                                     # 手がかりの言葉(書いた仕草だけ置き換える)
            wave: ["^またね", "バイバイ"]
    """
    motion = motion or {}
    if not isinstance(motion, Mapping):
        raise ValueError("motion: は項目の並び(gestures: / cues:)で書いてください")
    allowed = motion.get("gestures")
    if allowed is not None:
        if not isinstance(allowed, list):
            raise ValueError("motion.gestures は仕草の名前の並び([bow, nod] など)で書いてください")
        allowed = [_known(str(g), "motion.gestures") for g in allowed]
    cues = motion.get("cues") or {}
    if not isinstance(cues, Mapping):
        raise ValueError("motion.cues は「仕草の名前: [言葉, ...]」の並びで書いてください")
    parsed: dict[str, list[str]] = {}
    for name, words in cues.items():
        key = _known(str(name), "motion.cues")
        if isinstance(words, str):
            words = [words]
        if not isinstance(words, list) or not all(isinstance(w, str) and w for w in words):
            raise ValueError(f"motion.cues.{key} は言葉の並びで書いてください")
        parsed[key] = words
    return GestureGuesser(parsed, allowed)


def _known(name: str, where: str) -> str:
    g = normalize(name)
    if g is None:
        names = ", ".join(GESTURES)
        raise ValueError(f"{where} に知らない仕草があります: {name!r}(使えるのは {names})")
    return g
