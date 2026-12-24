"""フォルダを歩いてファイルを見つけ、文字にして、見出しごとの塊に分ける。読むだけで書かない。"""

from __future__ import annotations

import os
import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from pathlib import Path

from sentinel_core.memory.export.service import MANIFEST
from sentinel_core.token_budget import estimate_tokens
from sentinel_core.tools.files.roots import is_hidden

SUFFIXES = (".md", ".txt")
# 分け方を変えたら上げる(変わっていないファイルも、次の読み直しで分け直す)
RULE_VERSION = 1
# これより短い節は、次の節とまとめる(見出しだけの細かい塊が並ぶと、探しても中身が足りない)
_SMALL_TOKENS = 150

_FRONT_MATTER = re.compile(r"\A---\s*\n.*?\n(?:---|\.\.\.)\s*(?:\n|\Z)", re.DOTALL)
_COMMENT = re.compile(r"<!--.*?-->|%%.*?%%", re.DOTALL)
_EMBED = re.compile(r"!\[\[[^\]]*\]\]|!\[[^\]]*\]\([^)]*\)")  # 画像などの埋め込み
_WIKI_LINK = re.compile(r"\[\[([^\]|]*)(?:\|([^\]]*))?\]\]")  # [[行き先]] / [[行き先|見せる文]]
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_SENTENCE = re.compile(r"(?<=[。!?！？\n])")


class UnreadableError(Exception):
    """読めないファイル(画面にそのまま見せる文を持つ)。"""


@dataclass(frozen=True)
class Found:
    path: Path
    size: int
    mtime: float


@dataclass(frozen=True)
class Chunk:
    heading: str  # 見出しの道すじ(「環境づくり › 仮想環境」)。見出しが無ければ空
    text: str


def find_files(root: Path, skip: Collection[Path]) -> Iterator[Found]:
    """フォルダの中の .md / .txt を、名前の順に。

    読まない所: 隠しフォルダ(.obsidian・.git など)、記憶の書き出し先(自分の記憶を知識として
    読み直す堂々巡りになるため。控えのファイルがあるフォルダは、前の書き出し先とみなす)。
    リンクはたどらない(選んだフォルダの外まで読まないため)。
    """
    skipped = {_key(p) for p in skip}
    for base, dirs, files in os.walk(root, followlinks=False):
        here = Path(base)
        if _key(here) in skipped or MANIFEST in files:
            dirs[:] = []
            continue
        dirs[:] = sorted(d for d in dirs if not is_hidden(here / d))
        for name in sorted(files):
            path = here / name
            if path.suffix.lower() not in SUFFIXES or is_hidden(path) or path.is_symlink():
                continue
            try:
                st = path.stat()
            except OSError:
                continue  # 見つけた直後に消えたファイル
            yield Found(path, st.st_size, st.st_mtime)


def _key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def decode(data: bytes) -> str:
    """文字にする。UTF-8 のほか、昔のメモ帳の Shift_JIS と UTF-16 も読む。"""
    utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    codecs = ["utf-16"] if utf16 else ["utf-8-sig", "cp932"]
    for codec in codecs:
        try:
            text = data.decode(codec)
        except UnicodeDecodeError:
            continue
        if "\x00" in text:
            break  # 名前は .txt でも、中身は文章ではない
        return text.replace("\r\n", "\n").replace("\r", "\n")
    raise UnreadableError("文字として読めませんでした(UTF-8 で保存し直してください)")


def clean(text: str) -> str:
    """文章ではない部分(先頭の設定欄・コメント・画像)を除き、[[リンク]] をただの文にする。"""
    text = _FRONT_MATTER.sub("", text)
    text = _COMMENT.sub("", text)
    text = _EMBED.sub("", text)
    return _WIKI_LINK.sub(lambda m: m.group(2) or m.group(1), text)


def split(text: str, *, title: str, markdown: bool, max_tokens: int) -> list[Chunk]:
    """見出しごとに、max_tokens までの塊に分ける。短い節は次の節とまとめる。"""
    out: list[Chunk] = []
    held: tuple[list[str], str] | None = None  # まだ短くて、次とまとめたい塊
    for trail, body in _sections(clean(text), title) if markdown else [([], clean(text))]:
        body = body.strip()
        if not body:
            continue
        if held is not None:
            before, held_text = held
            # 道すじは共通する所までにし(片方の見出しだけを出典に出さない)、
            # そこから外れた見出しは文の中に残す
            common = _common(before, trail)
            head = f"{before[-1]}\n{held_text}" if len(common) < len(before) else held_text
            joined = f"{head}\n\n{trail[-1] if trail else ''}\n{body}"
            if estimate_tokens(joined) <= max_tokens:
                body, trail = joined, common
            else:
                out.append(Chunk(" › ".join(before), held_text))
            held = None
        if estimate_tokens(body) < _SMALL_TOKENS:
            held = (trail, body)
            continue
        out += [Chunk(" › ".join(trail), part) for part in _parts(body, max_tokens)]
    if held is not None:
        out.append(Chunk(" › ".join(held[0]), held[1]))
    return out


def _common(a: list[str], b: list[str]) -> list[str]:
    """2つの節の見出しの道すじの、共通する所まで。"""
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return a[:n]


def _sections(text: str, title: str) -> list[tuple[list[str], str]]:
    """(見出しの道すじ, その下の文) の一覧。コードの囲みの中の # は見出しにしない。"""
    out: list[tuple[list[str], str]] = []
    trail: list[tuple[int, str]] = []
    lines: list[str] = []
    fenced = False

    def close() -> None:
        # ファイル名と同じ見出しは、出典で二重になるので道すじに入れない
        out.append(([name for _, name in trail if name != title], "\n".join(lines)))
        lines.clear()

    for line in text.split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
        m = None if fenced else _HEADING.match(line)
        if m is None:
            lines.append(line)
            continue
        close()
        level = len(m.group(1))
        trail = [t for t in trail if t[0] < level]
        if m.group(2):
            trail.append((level, m.group(2)))
    close()
    return out


def _parts(text: str, max_tokens: int) -> list[str]:
    """長い文を、段落 → 文 → 文字数の順に、なるべく切れ目のよい所で分ける。"""
    if estimate_tokens(text) <= max_tokens:
        return [text]
    out: list[str] = []
    now = ""
    for piece in _pieces(text, max_tokens):
        if now and estimate_tokens(now + piece) > max_tokens:
            out.append(now.strip())
            now = ""
        now += piece
    if now.strip():
        out.append(now.strip())
    return [p for p in out if p]


def _pieces(text: str, max_tokens: int) -> Iterator[str]:
    for para in re.split(r"(?<=\n\n)", text):
        if estimate_tokens(para) <= max_tokens:
            yield para
            continue
        for sentence in _SENTENCE.split(para):
            # 1文が長すぎるもの(区切りの無い表など)は文字数で切る。
            # 見積もりは1文字1トークン以下なので、max_tokens 文字ずつなら必ず収まる
            for i in range(0, len(sentence), max_tokens):
                yield sentence[i : i + max_tokens]
