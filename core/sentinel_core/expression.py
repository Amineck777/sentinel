"""返答の感情(アバターの表情)を決める。

アバターの表情は 2 つの手がかりから決める(学習ノート 07):

1. 感情タグ: モデルが `[joy]` のように書いたら、それに従う。タグは画面にも声にも出さず、
   ここで取り除く。次のタグが来るまで同じ感情を保つ
2. 言葉からの推測: タグが無いモデル(今のエヴァなど)でも表情が動くよう、文ごとに
   「嬉しい」「申し訳」などの言葉から控えめに推測する。見つからなければ neutral

どちらも「文」(tts/sentences.py と同じ切り方)の単位で決めるので、声の文と表情の切り替えがそろう。

同じ流れで、文ごとの仕草(お辞儀など。gesture.py)も決める(ADR 0121 PR4)。
仕草タグ `[bow]` も感情タグと同じ括弧なので、ここで一緒に抜き取る。
"""

from __future__ import annotations

from typing import NamedTuple

from sentinel_core import gesture as gestures
from sentinel_core.gesture import GestureGuesser
from sentinel_core.tts.sentences import SentenceSplitter

# 画面(アバター)とやりとりする感情の名前。VRM の表情への対応はアバター側が持つ
EMOTIONS = ("neutral", "joy", "fun", "sorrow", "angry", "surprised")
_ALIASES = {
    "happy": "joy",
    "relaxed": "fun",
    "sad": "sorrow",
    "surprise": "surprised",
    "anger": "angry",
    "calm": "neutral",
}
# タグの開き・閉じ(全角も受ける)。これより長い [...] はタグではない(Markdown のリンクなど)
_OPEN = "[［"
_CLOSE = "]］"
MAX_TAG = 12

# 言葉から推測するときの手がかり。落ち着いたメイドの口調で出やすいものだけ、控えめに
_CUES: dict[str, tuple[str, ...]] = {
    "sorrow": ("申し訳", "残念", "寂し", "さみし", "悲し", "心配", "ごめんなさい", "つらい"),
    "joy": ("嬉し", "うれし", "よかった", "良かった", "ありがと", "おめでと", "何より", "素敵"),
    "surprised": ("まあ", "えっ", "驚", "びっくり", "まさか"),
    "angry": ("いけません", "だめです", "ダメです", "許しません"),
    "fun": ("楽し", "面白", "おもしろ", "ふふ"),
}


def normalize(name: str) -> str | None:
    """タグの中身を感情の名前にする。知らない名前なら None(タグとして扱わない)。"""
    key = name.strip().lower()
    key = _ALIASES.get(key, key)
    return key if key in EMOTIONS else None


def guess_emotion(sentence: str) -> str:
    """文の言葉から感情を推測する。いちばん先に出てきた手がかりを採る。"""
    best: tuple[int, str] | None = None
    for emotion, cues in _CUES.items():
        for cue in cues:
            i = sentence.find(cue)
            if i >= 0 and (best is None or i < best[0]):
                best = (i, emotion)
    return best[1] if best else "neutral"


class TagFilter:
    """トークンの流れから感情タグと仕草タグを抜き出す。タグがトークンの境目で割れても扱える。"""

    def __init__(self) -> None:
        self._pending = ""

    def feed(self, delta: str) -> list[str | Tag | GestureTag]:
        """文字列とタグを出てきた順に返す。閉じていないタグの候補は次回へ持ち越す。"""
        text, self._pending = self._pending + delta, ""
        items: list[str | Tag | GestureTag] = []
        buf: list[str] = []
        i = 0
        while i < len(text):
            ch = text[i]
            if ch not in _OPEN:
                buf.append(ch)
                i += 1
                continue
            close = next((j for j in range(i + 1, len(text)) if text[j] in _CLOSE), -1)
            if close < 0:
                if len(text) - i <= MAX_TAG:
                    self._pending = text[i:]  # まだ閉じていない。続きを待つ
                    break
                buf.append(ch)
                i += 1
                continue
            tag = _parse_tag(text[i + 1 : close]) if close - i <= MAX_TAG else None
            if tag is None:
                buf.append(ch)
                i += 1
                continue
            if buf:
                items.append("".join(buf))
                buf = []
            items.append(tag)
            i = close + 1
            if i < len(text) and text[i] == " ":
                i += 1  # 「[joy] はい」の空白も一緒に消す
        if buf:
            items.append("".join(buf))
        return items

    def flush(self) -> str:
        rest, self._pending = self._pending, ""
        return rest


class Tag(str):
    """TagFilter が返す「感情タグ」。ただの文字列と区別するための印"""


class GestureTag(str):
    """TagFilter が返す「仕草タグ」(gesture.py の名前)。感情タグとも文字列とも区別する"""


def _parse_tag(inner: str) -> Tag | GestureTag | None:
    """[...] の中身を感情タグか仕草タグにする。どちらでもなければ None(ただの文字)。"""
    emotion = normalize(inner)
    if emotion is not None:
        return Tag(emotion)
    gesture = gestures.normalize(inner)
    return GestureTag(gesture) if gesture is not None else None


class Line(NamedTuple):
    """閉じた 1 文と、その文の表情・仕草。

    gesture が None なら仕草なし。source は "tag"(モデルが書いた)か "guess"(言葉から推測)。
    cue は推測に使った手がかりの言葉(ログで見直すため。タグなら None)。
    """

    text: str
    emotion: str
    gesture: str | None = None
    source: str | None = None
    cue: str | None = None


class TurnExpression:
    """1ターン分。トークンを受け取り、画面に出す文字と「閉じた文とその表情・仕草」を返す。

    guesser が None なら、仕草は言葉から推測しない(タグだけに従う)。
    """

    def __init__(self, guesser: GestureGuesser | None = None) -> None:
        self._tags = TagFilter()
        self._splitter = SentenceSplitter()
        self._explicit: str | None = None
        self._guesser = guesser
        # 仕草タグは次に閉じる文 1 つにだけ付ける(表情のように持ち越さない)
        self._next_gesture: str | None = None
        # このターンでモデルが書いた感情タグ(書いた順)。疑似感情の「自己申告」に使う(ADR 0118)
        self.tags: list[str] = []

    def feed(self, delta: str) -> tuple[str, list[Line]]:
        clean: list[str] = []
        done: list[Line] = []
        for item in self._tags.feed(delta):
            if isinstance(item, (Tag, GestureTag)):
                # 前の文が句点まで来ていたら、それは前の感情(・仕草)のまま閉じる
                done += self._label(self._splitter.close_finished())
                if isinstance(item, Tag):
                    self._explicit = str(item)
                    self.tags.append(str(item))
                else:
                    self._next_gesture = str(item)
            else:
                clean.append(item)
                done += self._label(self._splitter.feed(item))
        return "".join(clean), done

    def flush(self) -> tuple[str, list[Line]]:
        """ターンの終わり。持ち越していた文字(閉じなかった [ など)と残りの文を返す。"""
        rest = self._tags.flush()
        sentences = self._splitter.feed(rest) + self._splitter.flush()
        return rest, self._label(sentences)

    def _label(self, sentences: list[str]) -> list[Line]:
        lines: list[Line] = []
        for s in sentences:
            emotion = self._explicit or guess_emotion(s)
            tagged, self._next_gesture = self._next_gesture, None
            if tagged is not None:
                # Pack の motion.gestures で使わないことにした仕草は、タグでも出さない
                if self._guesser is None or tagged in self._guesser.allowed:
                    lines.append(Line(s, emotion, tagged, "tag"))
                else:
                    lines.append(Line(s, emotion))
                continue
            guess = self._guesser.guess(s) if self._guesser else None
            if guess is not None:
                lines.append(Line(s, emotion, guess.gesture, "guess", guess.cue))
            else:
                lines.append(Line(s, emotion))
        return lines
