"""ファイルの道具が「触ってよいフォルダ」(ADR 0123 PR4)。

ファイルの道具は、ここで決めたフォルダの中しか見えない。パスは必ず resolve() を通し、
実体(.. やリンクをたどった先)がフォルダの中にあるかを確かめてから使う。

- フォルダの一覧は kv(tools.files.roots)に JSON で置く。歯車の「道具」で足し引きする
- 一度も設定していなければ「ドキュメント\\エヴァ」だけ(初めて使うときに作る。
  2026-12-12 悠斗の決定)
- 隠しファイル・システムファイル・名前が . で始まるもの・秘密を入れがちなファイル(.env など)は
  見せない(探す一覧にも出さず、読む・動かす・消すもできない)
"""

from __future__ import annotations

import json
import os
import stat
import unicodedata
from pathlib import Path
from typing import Protocol

from platformdirs import user_documents_dir

ROOTS_KEY = "tools.files.roots"
DEFAULT_FOLDER_NAME = "エヴァ"

# 名前で見せないファイル(秘密やシステムの設定を入れがちなもの)。小文字で比べる
_DENY_NAMES = frozenset(
    {
        ".env",
        "desktop.ini",
        "thumbs.db",
        "id_rsa",
        "id_ed25519",
        "credentials.json",
        "secrets.json",
    }
)
_DENY_SUFFIXES = (".key", ".pem", ".pfx", ".p12", ".kdbx")


class FileAccessError(Exception):
    """触ってよいフォルダの外・見せないファイル・無いファイルなど。文はそのままエヴァへ渡す。"""


class KV(Protocol):
    def get_state(self, key: str) -> str | None: ...

    def set_state(self, key: str, value: str) -> None: ...


def default_root() -> Path:
    """一度も設定していないときのフォルダ(ドキュメント\\エヴァ)。"""
    return Path(user_documents_dir()) / DEFAULT_FOLDER_NAME


def is_hidden(path: Path) -> bool:
    """見せないファイル・フォルダか(名前と、Windows の隠し・システムの印で見る)。"""
    name = path.name.lower()
    if name.startswith(".") or name in _DENY_NAMES or name.endswith(_DENY_SUFFIXES):
        return True
    try:
        attrs = getattr(os.stat(path, follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        return False
    hidden = getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 2)
    system = getattr(stat, "FILE_ATTRIBUTE_SYSTEM", 4)
    return bool(attrs & (hidden | system))


class FileRoots:
    def __init__(self, kv: KV | None, default: Path | None = None) -> None:
        self._kv = kv
        self._default = default or default_root()

    @property
    def default(self) -> Path:
        return self._default

    def custom(self) -> bool:
        """歯車で一覧を決めたか(False なら既定のフォルダだけ)。"""
        return bool(self._kv and self._kv.get_state(ROOTS_KEY))

    def roots(self, *, create_default: bool = True) -> list[Path]:
        """触ってよいフォルダ(実体のパス)。無くなったフォルダは除く。

        一度も設定していなければ既定のフォルダ。create_default なら、無ければ作る。
        """
        raw = self._kv.get_state(ROOTS_KEY) if self._kv else None
        if raw:
            try:
                paths = [Path(p) for p in json.loads(raw) if isinstance(p, str)]
            except ValueError:
                paths = []
            return [p.resolve() for p in paths if p.is_dir()]
        if create_default:
            self._default.mkdir(parents=True, exist_ok=True)
        return [self._default.resolve()] if self._default.is_dir() else []

    def set_roots(self, paths: list[str]) -> list[Path]:
        """一覧を決め直す。空の一覧なら既定に戻す。無いフォルダは ValueError。"""
        if self._kv is None:
            raise ValueError("フォルダの一覧を保存する場所がありません")
        resolved: list[Path] = []
        for p in paths:
            path = Path(p).expanduser()
            if not path.is_absolute() or not path.is_dir():
                raise ValueError(f"フォルダが見つかりません: {p}")
            rp = path.resolve()
            if rp not in resolved:
                resolved.append(rp)
        self._kv.set_state(ROOTS_KEY, json.dumps([str(p) for p in resolved], ensure_ascii=False))
        return resolved if resolved else self.roots(create_default=False)

    def resolve(self, path: str, *, must_exist: bool = True) -> Path:
        """道具に渡されたパスを、触ってよいフォルダの中の実体のパスにする。

        - 相対パス(「議事録.md」「メモ/買い物.md」)は、各フォルダの下で探す。
          must_exist なら在るものの最初、そうでなければ最初のフォルダの下
        - 絶対パスはそのまま確かめる
        - 外を指していたら・見せないものなら FileAccessError
        """
        text = (path or "").strip().strip("\"'「」『』")
        if not text:
            raise FileAccessError("ファイルの名前が分かりません")
        roots = self.roots()
        if not roots:
            raise FileAccessError("触ってよいフォルダがありません(歯車の「道具」で足してください)")
        given = Path(text).expanduser()
        if not given.is_absolute():
            given = _strip_root_names(given, roots)
        candidates = [given] if given.is_absolute() else [r / given for r in roots]
        if must_exist and not given.suffix:
            # 「テスト」のように拡張子を省いて呼ばれたら、メモの既定(.md)も探す
            candidates += [c.with_name(c.name + ".md") for c in candidates]
        if must_exist:
            found = next((c for c in candidates if c.exists()), None)
            if found is None:
                raise FileAccessError(f"『{text}』が見つかりません")
            target = found.resolve()
        else:
            target = candidates[0].resolve()
        root = self.root_of(target, roots)
        if root is None:
            raise FileAccessError(f"『{text}』は触ってよいフォルダの外です")
        # フォルダから先の各部分(とファイル自身)が見せないものでないか
        rel = target.relative_to(root)
        probe = root
        for part in rel.parts:
            probe = probe / part
            if is_hidden(probe) if probe.exists() else part.startswith("."):
                raise FileAccessError(f"『{text}』は扱えないファイルです")
        return target

    def root_of(self, target: Path, roots: list[Path] | None = None) -> Path | None:
        for r in roots if roots is not None else self.roots():
            if target == r or target.is_relative_to(r):
                return r
        return None

    def display(self, target: Path) -> str:
        """エヴァとカードに見せる短い名前(「エヴァ/メモ/買い物.md」)。"""
        root = self.root_of(target)
        if root is None:
            return target.name
        rel = target.relative_to(root)
        return str(Path(root.name) / rel) if rel.parts else root.name


# 「ドキュメントに作って」と頼まれると、振り分け役は「ドキュメント/テスト.txt」のように
# フォルダ名を頭に付けがち(2026-12-12 実機)。触ってよいフォルダ自身とその親を指す頭は外す
_FOLDER_ALIASES = frozenset({"ドキュメント", "documents", "マイドキュメント", "mydocuments"})


def _strip_root_names(given: Path, roots: list[Path]) -> Path:
    """相対パスの頭にある「ドキュメント」「エヴァ」など、触ってよいフォルダそのものの名前を外す。"""
    names = set(_FOLDER_ALIASES)
    for r in roots:
        names.add(_norm(r.name))
        names.add(_norm(r.parent.name))
    parts = list(given.parts)
    while len(parts) > 1 and _norm(parts[0]) in names:
        parts.pop(0)
    return Path(*parts)


def _norm(name: str) -> str:
    return "".join(unicodedata.normalize("NFKC", name).lower().split())
