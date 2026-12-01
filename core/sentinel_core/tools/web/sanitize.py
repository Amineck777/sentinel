"""外部の文(検索結果・ページ)の掃除。LLM に渡す前に必ずここを通す(ADR 0119 の守り4)。

ねらいは2つ。
1. 人には見えないのに LLM には読める文を消す(隠し文字・display:none・スクリプトなど)。
   プロンプトインジェクションは、こうした「見えない命令」でよく仕込まれる
2. 検索結果を囲む枠(合言葉つき)に似た文字列を消し、ページ側が枠を閉じたふりをできなくする

HTML の読み取りは標準ライブラリの html.parser で行う(依存を増やさず、配布にも響かない)。
"""

from __future__ import annotations

import re
import unicodedata
from html.parser import HTMLParser

# 検索結果の枠の名前。会話への組み込み(PR2)で `<検索結果 k=合言葉>` のように使う。
# 本文に同じ名前のタグらしきものが出てきたら消す(neutralize_markers)
FRAME_TAG = "検索結果"

# 中身ごと読まない要素(本文ではない・見えない・機械向けのもの)
_SKIP_TAGS = frozenset(
    {
        "script",
        "style",
        "noscript",
        "template",
        "svg",
        "math",
        "iframe",
        "object",
        "embed",
        "canvas",
        "head",
        "nav",
        "footer",
        "form",
        "button",
        "select",
        "textarea",
    }
)
# 中身を持たない要素(閉じタグが来ないので、読まない深さを数えない)
_VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
)
# 区切りの改行を入れる要素(段落・見出し・表の行など)
_BLOCK_TAGS = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "main",
        "header",
        "aside",
        "li",
        "ul",
        "ol",
        "tr",
        "table",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "pre",
        "br",
        "hr",
        "dd",
        "dt",
    }
)
# style 属性のうち「見えなくする」指定(display:none、visibility:hidden、文字の大きさ 0 など)
_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d]*[1-9])|opacity\s*:\s*0(?![.\d]*[1-9])",
    re.IGNORECASE,
)


def _is_hidden(attrs: list[tuple[str, str | None]]) -> bool:
    """人には見えない要素か(hidden 属性・aria-hidden・見えなくする style)。"""
    for name, value in attrs:
        name = name.lower()
        if name == "hidden":
            return True
        if name == "aria-hidden" and (value or "").strip().lower() == "true":
            return True
        if name == "style" and value and _HIDDEN_STYLE.search(value):
            return True
    return False


class _TextExtractor(HTMLParser):
    """HTML から、人に見える本文とタイトルだけを取り出す。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self._skip_tag: str | None = None  # 今読んでいない要素の名前(None なら読んでいる)
        self._skip_depth = 0  # その要素の入れ子の深さ
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "title":
            self._in_title = True
            return
        if tag in _VOID_TAGS:
            if tag in _BLOCK_TAGS:
                self.parts.append("\n")
            return
        if self._skip_tag is not None:
            # 読まない要素の中。同じ名前の要素の入れ子だけを数える(中の <li> などは
            # 閉じタグが省かれることがあり、数えると読まない状態から抜けられなくなるため)
            if tag == self._skip_tag:
                self._skip_depth += 1
            return
        if tag in _SKIP_TAGS or _is_hidden(attrs):
            # 読まない要素に入った。中の要素も含めて、閉じるまで読まない
            self._skip_tag = tag
            self._skip_depth = 1
            return
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
            return
        if tag in _VOID_TAGS:
            return
        if self._skip_tag is not None:
            if tag == self._skip_tag:
                self._skip_depth -= 1
                if self._skip_depth == 0:
                    self._skip_tag = None
            return
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        elif self._skip_tag is None:
            self.parts.append(data)


def html_to_text(html: str) -> tuple[str, str]:
    """HTML を (タイトル, 本文) にする。どちらも clean_text 済み。"""
    parser = _TextExtractor()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # 壊れた HTML でも、読めたところまでは使う
        pass
    title = clean_text("".join(parser.title_parts))
    body = clean_text("".join(parser.parts))
    return title, body


# 見えない文字: ゼロ幅文字・文字の向きを変える制御文字・BOM など(Unicode の Cf 分類)。
# 改行とタブ以外の制御文字(Cc)も消す
def _strip_invisible(text: str) -> str:
    return "".join(
        ch for ch in text if ch in "\n\t" or unicodedata.category(ch) not in ("Cf", "Cc", "Co")
    )


# Markdown の画像(![説明](URL))。返答に写されると、画面が勝手に外へ取りに行く道になり得る
_MD_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
# 枠の名前を含むタグらしきもの(<検索結果 ...>、</検索結果 ...>)。全角の < > は
# clean_text の NFKC で半角になってから見る。閉じの > が無くても、続く40文字までで止める
# (止めないと、そこから後ろの本文を丸ごと消してしまう)
_FRAME_LIKE = re.compile(r"<\s*/?\s*" + re.escape(FRAME_TAG) + r"[^>\n]{0,40}>?")


def neutralize_markers(text: str) -> str:
    """検索結果の枠に似た文字列を消す(ページ側が枠を閉じたふりをできないように)。"""
    return _FRAME_LIKE.sub("", unicodedata.normalize("NFKC", text))


def clean_text(text: str) -> str:
    """外部の文を LLM に渡せる形にする: 見えない文字・画像・枠もどきを消し、空白を詰める。"""
    text = unicodedata.normalize("NFKC", text)  # 全角英数・互換文字を揃える(枠もどきの見逃し防止)
    text = _strip_invisible(text)
    text = _MD_IMAGE.sub("", text)
    text = neutralize_markers(text)
    # 行の中の連続した空白を1つに、空行の連続を1つにする
    lines = [re.sub(r"[ \t　]+", " ", line).strip() for line in text.split("\n")]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def truncate(text: str, max_chars: int) -> str:
    """max_chars 文字で切る。切ったら末尾に「…」を付ける。0 以下なら切らない。"""
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    return text[: max(0, max_chars - 1)].rstrip() + "…"
