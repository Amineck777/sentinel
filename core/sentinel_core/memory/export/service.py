"""記憶をフォルダへ書き出す。変わった分だけ書き、人が直したファイルは上書きしない。

「人が直したか」は、前に書いた中身の指紋(SHA-256)を書き出し先の `.sentinel-export.json` に
控えておき、今のファイルの指紋と比べて見分ける。控えに無いファイル(人が置いたもの)には触らない。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sentinel_core.db import Store
from sentinel_core.db.store import now_iso
from sentinel_core.memory.export.render import README_KEY, Doc, collect
from sentinel_core.memory.export.settings import ExportSettings

log = logging.getLogger("sentinel.memory.export")

MANIFEST = ".sentinel-export.json"
_TEMP = ".sentinel-export.tmp"
# 結果に名前を載せる、直されたファイルの数の上限(件数は全部数える)
_MAX_LISTED = 20


class ExportError(Exception):
    """書き出せなかった(画面にそのまま見せる文を持つ)。"""


@dataclass
class _Manifest:
    """書き出し先に置く控え。"""

    db_id: str = ""  # どの記憶データから書き出したか
    files: dict[str, dict[str, str]] = field(default_factory=dict)  # キー → path と hash
    # 書いている最中の新しい中身の指紋。途中で電源が落ちても、次の回に
    # 「書きかけの自分のファイル」を「人が直したファイル」と取り違えないために先に控える
    writing: list[str] = field(default_factory=list)


@dataclass
class _Plan:
    doc: Doc
    path: str  # 書き出し先からの相対パス("/" 区切り)
    text: bytes = b""


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class MemoryExporter:
    def __init__(
        self,
        store: Store,
        names: Callable[[], Mapping[str, str]],
        active_name: Callable[[], str],
    ) -> None:
        """names: キャラの id → 表示名。active_name: いまのキャラの名前(説明の文に使う)。"""
        self._store = store
        self._names = names
        self._active_name = active_name
        self.settings = ExportSettings(store)
        # ボタンと夜の自動が重なっても、同じフォルダへ同時に書かない
        self._lock = asyncio.Lock()

    async def run(self) -> dict[str, Any]:
        """今すぐ書き出す。書けなければ ExportError。結果は歯車に出すため保存する。"""
        async with self._lock:
            names, active = dict(self._names()), self._active_name()
            folder = self.settings.folder()
            try:
                # 数千ファイルを読み書きするので、チャットを止めないよう別スレッドで行う
                result = await asyncio.to_thread(self._export, folder, names, active)
            except (ExportError, OSError) as e:
                message = str(e) if isinstance(e, ExportError) else f"フォルダへ書けません: {e}"
                self.settings.save_last({"at": now_iso(), "dir": str(folder), "error": message})
                raise ExportError(message) from e
            self.settings.mark_used()
            self.settings.save_last(result)
            return result

    async def run_nightly(self) -> dict[str, Any] | None:
        """夜の振り返りから呼ぶ。書き出し先を決めていない・切ってあるなら何もしない(None)。"""
        if not (self.settings.ready() and self.settings.nightly()):
            return None
        return await self.run()

    async def after_purge(self) -> None:
        """記憶を完全に削除したあと、書き出したファイルからも消す。

        夜の自動を切っていても行う(「完全に削除」したのに、読めるファイルが残らないように)。
        失敗しても削除そのものは終わっているので、記録だけする(歯車の「前回」に出る)。
        """
        if self.settings.ready():
            with contextlib.suppress(ExportError):
                await self.run()

    # --- ここから下は別スレッドで動く ---

    def _export(self, root: Path, names: dict[str, str], active: str) -> dict[str, Any]:
        root.mkdir(parents=True, exist_ok=True)
        manifest = _load(root)
        db_id = self.settings.db_id()
        # 別の記憶データ(作り直した DB・開発用の DB)のフォルダへ書くと、前の記憶のファイルを
        # 「もう無い記憶」として全部消してしまう。控えの意味が無くなるので断る
        if manifest.db_id and manifest.db_id != db_id:
            raise ExportError(
                "このフォルダには、別の記憶データから書き出したファイルがあります。"
                "消さずに残すため、書き出しをやめました。別のフォルダを選んでください"
            )
        manifest.db_id = db_id
        docs = collect(self._store.path, names, active)
        now_hash = {k: _hash_of(root, f["path"]) for k, f in manifest.files.items()}
        known = set(manifest.writing)
        edited = {
            k: f["path"]
            for k, f in manifest.files.items()
            if now_hash[k] is not None and now_hash[k] != f["hash"] and now_hash[k] not in known
        }
        plans = _assign_paths(root, docs, manifest, edited, known)
        # 名前が全部決まってから中身を作る([[リンク]] は相手のファイル名で書くため)
        stems = {p.doc.key: Path(p.path).stem for p in plans}
        for p in plans:
            p.text = p.doc.text(stems.get).encode("utf-8")
        # 前の回が途中で止まっていたら、その時の指紋もまだ要る(うまく終わるまで捨てない)
        manifest.writing = sorted(known | {_hash(p.text) for p in plans})
        _save(root, manifest)
        counts = {"written": 0, "unchanged": 0, "removed": 0}
        old = dict(manifest.files)
        kept = {k: v for k, v in edited.items() if k in stems}
        for p in plans:
            new_hash = _hash(p.text)
            same = _hash_of(root, p.path) == new_hash
            if same:
                kept.pop(p.doc.key, None)  # 直してあっても、今の記憶と同じ中身なら元どおり
            if p.doc.key in kept:
                continue
            if not same:
                _write(root, p.path, p.text)
            if p.doc.key != README_KEY:  # 説明は記憶ではないので数えない
                counts["unchanged" if same else "written"] += 1
            manifest.files[p.doc.key] = {"path": p.path, "hash": new_hash}
        # Windows は大文字と小文字を区別しないので、そろえてから「今使っている場所か」を見る
        in_use = {p.path.casefold() for p in plans}
        # 忘れた・消した記憶のファイルのうち、人が直してあったので残したもの
        left = []
        for key, entry in old.items():
            path = entry["path"]
            if key in edited:
                if key not in stems:
                    left.append(path)
                continue  # 控えも前のまま残す(直したままなら、次の回も同じように見分ける)
            if key not in stems:
                del manifest.files[key]
            if path.casefold() not in in_use and _remove(root, path):
                # 名前が変わっただけの記憶は「消した」に数えない
                counts["removed"] += key not in stems
        manifest.writing = []
        _save(root, manifest)
        edited_paths = sorted(kept.values())
        return {
            "at": now_iso(),
            "dir": str(root),
            "total": len(plans) - 1,  # 説明(README)は記憶ではないので数えない
            **counts,
            "edited": len(edited_paths),
            "edited_files": edited_paths[:_MAX_LISTED],
            "left": len(left),
            "left_files": sorted(left)[:_MAX_LISTED],
        }


def _assign_paths(
    root: Path, docs: list[Doc], manifest: _Manifest, edited: dict[str, str], known: set[str]
) -> list[_Plan]:
    """1件ずつファイル名を決める。直されたファイルを見つけたら edited に足す。

    [[リンク]] はファイル名だけで相手を指すので、フォルダが違っても同じ名前は使わない。
    """
    owned = {f["path"].casefold() for f in manifest.files.values()}
    # 直されたファイルは動かさないので、その名前を先に押さえる
    taken = {Path(p).stem.casefold() for p in edited.values()}
    plans = []
    for doc in docs:
        if doc.key in edited:
            plans.append(_Plan(doc, edited[doc.key]))
            continue
        # 重なったら「コーヒー (話題)」、それも重なったら id の終わりを付ける
        for stem in (doc.stem, f"{doc.stem} ({doc.label})", f"{doc.stem} ({doc.key[-8:]})"):
            path = f"{doc.folder}/{stem}.md" if doc.folder else f"{stem}.md"
            if stem.casefold() in taken:
                continue
            target = _inside(root, path)
            if target is None:
                continue
            if path.casefold() not in owned and target.exists():
                if not target.is_file():
                    continue  # 同じ名前のフォルダがある
                data = target.read_bytes()
                if _written_for(data, doc.key):
                    # 控えを無くしたが、前に書き出したこの記憶のファイル。直されたかどうかが
                    # もう分からないので、直されたものとして大事に扱う
                    if _hash(data) not in known:
                        edited[doc.key] = path
                        manifest.files[doc.key] = {"path": path, "hash": ""}
                elif _hash(data) not in known:
                    continue  # 人が置いた別のファイル。避けて別の名前にする
            break
        else:
            raise ExportError(f"ファイル名を決められませんでした: {doc.stem}")
        taken.add(stem.casefold())
        plans.append(_Plan(doc, path))
    return plans


def _written_for(data: bytes, key: str) -> bool:
    """前にこの記憶のために書き出したファイルか(先頭の YAML の id で見る)。"""
    text = data[:4000].decode("utf-8", errors="replace")
    if key == README_KEY:
        return MANIFEST in text  # 説明には id が無いので、控えの名前が書いてあるかで見る
    head = text.splitlines()[:4]
    return head[:1] == ["---"] and any(ln.startswith("id:") and key in ln for ln in head)


def _inside(root: Path, rel: str) -> Path | None:
    """書き出し先の中の場所。控えが書き換えられていても、外のファイルを触らないための確認。"""
    path = (root / rel).resolve()
    return path if path.is_relative_to(root.resolve()) and path != root.resolve() else None


def _hash_of(root: Path, rel: str) -> str | None:
    path = _inside(root, rel)
    return _hash(path.read_bytes()) if path is not None and path.is_file() else None


def _write(root: Path, rel: str, data: bytes) -> None:
    path = _inside(root, rel)
    if path is None:
        raise ExportError(f"書き出し先の外には書けません: {rel}")
    path.parent.mkdir(parents=True, exist_ok=True)
    # 途中で止まっても壊れたファイルが残らないよう、別名で書いてから入れ替える
    temp = root / _TEMP
    temp.write_bytes(data)
    os.replace(temp, path)


def _remove(root: Path, rel: str) -> bool:
    """書き出したファイルを消す。空になった年月のフォルダなども片付ける。"""
    path = _inside(root, rel)
    if path is None or not path.is_file():
        return False
    path.unlink()
    top = root.resolve()
    for parent in path.parents:
        if parent == top:
            break
        try:
            parent.rmdir()  # 空でなければ失敗する(人が置いたファイルがあれば残る)
        except OSError:
            break
    return True


def _load(root: Path) -> _Manifest:
    """控えを読む。無い・壊れているときは空(今あるファイルには触らない側に倒れる)。"""
    try:
        raw = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
        files = {
            str(k): {"path": str(v["path"]), "hash": str(v["hash"])}
            for k, v in raw["files"].items()
        }
        return _Manifest(str(raw["db_id"]), files, [str(h) for h in raw.get("writing", [])])
    except FileNotFoundError:
        return _Manifest()
    except (ValueError, KeyError, TypeError, AttributeError):
        log.warning("書き出しの控えが読めないため、作り直します: %s", root / MANIFEST)
        return _Manifest()


def _save(root: Path, manifest: _Manifest) -> None:
    data = {
        "version": 1,
        "db_id": manifest.db_id,
        "files": manifest.files,
        "writing": manifest.writing,
    }
    text = json.dumps(data, ensure_ascii=False, indent=1)
    _write(root, MANIFEST, text.encode("utf-8"))
