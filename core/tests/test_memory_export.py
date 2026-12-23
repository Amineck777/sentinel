"""記憶の Markdown 書き出し(memory/export/)のテスト。

- 1件1ファイル・フォルダの分け方・中身(YAML・関係・以前は)
- 忘れた記憶は書き出さず、前に書いたファイルも消す
- 人が直した・置いたファイルは上書きも削除もしない
- 別の記憶データのフォルダを消さない
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.db import Store
from sentinel_core.memory.export import ExportError, MemoryExporter
from sentinel_core.memory.export.names import safe_name
from sentinel_core.memory.export.service import MANIFEST
from sentinel_core.memory.export.settings import folder_warnings
from sentinel_core.memory.graph import MemoryGraph
from sentinel_core.memory.longterm import (
    Correction,
    Extraction,
    LongTermStore,
    NewEntity,
    NewEpisode,
    NewFact,
)
from sentinel_core.settings import Settings

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}


class Env:
    """記憶の DB と書き出し先ひとそろい。"""

    def __init__(self, base: Path, out: Path | None = None) -> None:
        base.mkdir(parents=True, exist_ok=True)
        self.store = Store(base / "t.db")
        self.lt = LongTermStore(self.store.path)
        self.graph = MemoryGraph(self.store.path)
        self.out = out or base / "書き出し"
        self.exporter = MemoryExporter(self.store, lambda: {"eva": "エヴァ"}, lambda: "エヴァ")
        self.exporter.settings.update({"dir": str(self.out)})

    def remember(
        self,
        facts: Sequence[str] = (),
        episode: str | None = None,
        entities: Sequence[tuple[str, str]] = (),
        corrections: Sequence[Correction] = (),
    ) -> None:
        sid = self.store.ensure_session(None, "eva")
        self.store.add_message(sid, "user", "話した", character_id="eva")
        self.store.add_message(sid, "assistant", "はい", character_id="eva")
        pending = self.lt.pending_messages(sid)
        ids = [m.id for m in pending]
        self.lt.save_extraction(
            session_id=sid,
            character_id="eva",
            messages=pending,
            result=Extraction(
                episode=NewEpisode(episode, 0.5, ids) if episode else None,
                facts=[NewFact("preference", f, "fact", 0.8, 0.5, None, ids) for f in facts],
                corrections=list(corrections),
                entities=[NewEntity(kind=k, name=n) for k, n in entities],
            ),
            model="eva",
            started_at="2026-12-21T01:00:00Z",
            duration_ms=1,
        )

    def run(self) -> dict[str, Any]:
        return asyncio.run(self.exporter.run())

    def files(self) -> list[str]:
        """書き出したファイル(説明と控えは除く)。"""
        return sorted(
            p.relative_to(self.out).as_posix()
            for p in self.out.rglob("*.md")
            if p.name != "README.md"
        )

    def read(self, rel: str) -> tuple[dict[str, Any], str]:
        _, head, body = (self.out / rel).read_text(encoding="utf-8").split("---\n", 2)
        return yaml.safe_load(head), body

    def fact_id(self, content: str) -> str:
        return next(f["id"] for f in self.graph.list_items("fact") if f["content"] == content)


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def test_safe_name_for_windows() -> None:
    assert safe_name('a/b:c*?"<>|[[d]]#^') == "a b c d"
    assert safe_name("..隠し. ") == "隠し"
    assert safe_name("CON") == "_CON"
    assert safe_name("com1.txt") == "_com1.txt"
    assert safe_name("改行\nあり") == "改行 あり"
    assert safe_name("???") == "名前なし"
    assert len(safe_name("あ" * 100)) == 40
    assert safe_name("か\u3099") == "が"  # 濁点が別の文字でも同じ名前にする


def test_one_file_per_memory_with_links(env: Env) -> None:
    env.remember(["コーヒーは浅煎りが好き"], "コーヒーの話をした", [("concept", "コーヒー")])
    res = env.run()
    day = env.graph.list_items("episode")[0]["ended_at"][:7]
    files = env.files()
    assert "事実/コーヒーは浅煎りが好き.md" in files
    assert "人・もの/コーヒー.md" in files
    ep = next(f for f in files if f.startswith("出来事/エヴァ/"))
    assert day[:4] in ep and ep.endswith("コーヒーの話をした.md")
    assert res["total"] == res["written"] == len(files) == 3  # README は記憶に数えない
    meta, body = env.read("事実/コーヒーは浅煎りが好き.md")
    assert meta["種類"] == "事実" and meta["分類"] == "好み" and meta["だれのこと"] == "マスター"
    assert meta["確信度"] == 0.8 and meta["id"] == env.fact_id("コーヒーは浅煎りが好き")
    assert body.strip().startswith("コーヒーは浅煎りが好き")
    assert "- 触れている: [[コーヒー]]" in body
    assert "[[コーヒーは浅煎りが好き]]" in (env.out / "人・もの/コーヒー.md").read_text("utf-8")
    # 2回目は何も書かない
    again = env.run()
    assert (again["written"], again["removed"], again["edited"]) == (0, 0, 0)


def test_old_version_goes_into_current_file(env: Env) -> None:
    env.remember(["東京に住んでいる"])
    old = env.fact_id("東京に住んでいる")
    env.run()
    env.graph.edit("fact", old, {"content": "大阪に住んでいる"})
    res = env.run()
    assert env.files() == ["事実/大阪に住んでいる.md"]
    assert res["removed"] <= 1
    _, body = env.read("事実/大阪に住んでいる.md")
    assert "## 以前は" in body and "東京に住んでいる" in body and "訂正前" in body


def test_forgotten_memory_is_not_exported_and_file_goes(env: Env) -> None:
    env.remember(["猫が好き", "犬が好き"])
    env.run()
    env.graph.set_status("fact", env.fact_id("猫が好き"), "forgotten")
    res = env.run()
    assert res["removed"] == 1
    assert env.files() == ["事実/犬が好き.md"]
    # しまった記憶は専用のフォルダへ移る
    env.graph.archive([("fact", env.fact_id("犬が好き"))], "テスト")
    env.run()
    assert env.files() == ["しまった記憶/犬が好き.md"]
    assert not (env.out / "事実").exists()  # 空になったフォルダは片付ける


def test_edited_file_is_never_overwritten(env: Env) -> None:
    env.remember(["猫が好き", "犬が好き"])
    env.run()
    path = env.out / "事実/猫が好き.md"
    original = path.read_bytes()
    path.write_text("自分のメモ", encoding="utf-8")
    env.graph.edit("fact", env.fact_id("猫が好き"), {"importance": 0.9})
    res = env.run()
    assert res["edited_files"] == ["事実/猫が好き.md"]
    assert path.read_text("utf-8") == "自分のメモ"
    # 忘れても、直したファイルは消さない(残したことを知らせる)
    env.graph.set_status("fact", env.fact_id("猫が好き"), "forgotten")
    res = env.run()
    assert (res["edited"], res["left_files"]) == (0, ["事実/猫が好き.md"])
    assert path.read_text("utf-8") == "自分のメモ"
    # 消してから書き出すと、書き出したままの中身に戻る
    dog = env.out / "事実/犬が好き.md"
    before = dog.read_bytes()
    dog.write_text("x", encoding="utf-8")
    dog.unlink()
    env.run()
    assert dog.read_bytes() == before and before != original


def test_foreign_file_with_same_name_is_kept(env: Env) -> None:
    (env.out / "事実").mkdir(parents=True)
    mine = env.out / "事実/猫が好き.md"
    mine.write_text("人が置いたファイル", encoding="utf-8")
    env.remember(["猫が好き"])
    env.run()
    assert mine.read_text("utf-8") == "人が置いたファイル"
    assert "事実/猫が好き (事実).md" in env.files()


def test_same_names_get_different_files(env: Env) -> None:
    # 先頭40字が同じ事実が3つ。名前だけで指すリンクが迷わないよう、全部違う名前になる
    env.remember([], None, [("concept", "あ" * 39)])
    env.remember(["あ" * 39])
    env.remember(["い" * 50 + "1", "う", "い" * 50 + "2"])
    env.run()
    stems = [Path(f).stem for f in env.files()]
    assert len(stems) == len({s.casefold() for s in stems}) == 5


def test_lost_manifest_keeps_edits_and_makes_no_copies(env: Env) -> None:
    env.remember(["猫が好き", "犬が好き"])
    env.run()
    before = env.files()
    (env.out / MANIFEST).unlink()
    (env.out / "事実/猫が好き.md").write_text(
        (env.out / "事実/猫が好き.md").read_text("utf-8") + "追記", encoding="utf-8"
    )
    res = env.run()
    assert env.files() == before
    assert res["edited_files"] == ["事実/猫が好き.md"]  # 同じ中身の方は、直されたと数えない
    assert not (env.out / "README (説明).md").exists()


def test_interrupted_run_is_not_mistaken_for_edits(env: Env, monkeypatch: Any) -> None:
    """途中で止まった回のファイルは、次の回に自分のものとして扱う。"""
    from sentinel_core.memory.export import service

    env.remember(["猫が好き", "犬が好き"])
    env.run()
    for f in env.graph.list_items("fact"):
        env.graph.edit("fact", f["id"], {"importance": 0.9})
    real, calls = service._write, []

    def failing(root: Path, rel: str, data: bytes) -> None:
        calls.append(rel)
        if len(calls) == 3:  # 控え → 1件目 → 2件目で失敗
            raise PermissionError("使用中")
        real(root, rel, data)

    monkeypatch.setattr(service, "_write", failing)
    with pytest.raises(ExportError):
        env.run()
    assert "使用中" in (env.exporter.settings.last() or {})["error"]
    monkeypatch.setattr(service, "_write", real)
    res = env.run()
    assert (res["edited"], res["written"], res["unchanged"]) == (0, 1, 1)


def test_refuses_folder_of_other_database(env: Env, tmp_path: Path) -> None:
    """作り直した DB で書き出して、前の記憶のファイルを全部消してしまわない。"""
    env.remember(["猫が好き"])
    env.run()
    other = Env(tmp_path / "other", env.out)
    with pytest.raises(ExportError, match="別の記憶データ"):
        other.run()
    assert env.files() == ["事実/猫が好き.md"]


def test_manifest_cannot_point_outside(env: Env, tmp_path: Path) -> None:
    env.remember(["猫が好き"])
    env.run()
    victim = tmp_path / "victim.md"
    victim.write_text("大事", encoding="utf-8")
    path = env.out / MANIFEST
    data = json.loads(path.read_text("utf-8"))
    data["files"]["x"] = {"path": "../victim.md", "hash": ""}
    path.write_text(json.dumps(data), encoding="utf-8")
    env.run()
    assert victim.read_text("utf-8") == "大事"


def test_nightly_needs_a_chosen_folder(env: Env) -> None:
    env.remember(["猫が好き"])
    env.exporter.settings.update({"dir": ""})
    assert asyncio.run(env.exporter.run_nightly()) is None  # まだ決めていない
    env.exporter.settings.update({"dir": str(env.out), "nightly": False})
    assert asyncio.run(env.exporter.run_nightly()) is None  # 切ってある
    env.exporter.settings.update({"nightly": True})
    assert asyncio.run(env.exporter.run_nightly()) is not None


def test_folder_warnings(tmp_path: Path) -> None:
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    assert folder_warnings(tmp_path / "repo" / "記憶") == ["git"]
    assert folder_warnings(tmp_path / "OneDrive - 個人" / "記憶") == ["cloud"]
    assert folder_warnings(tmp_path / "ふつう") == []


def test_api_and_purge(tmp_path: Path) -> None:
    env = Env(tmp_path / "data")  # 先に DB だけ作っておき、同じ場所でコアを起動する
    settings = Settings.load(data_dir=tmp_path)
    app = create_app(settings=settings, token=TOKEN, dev=True)
    with TestClient(app) as c:
        got = c.get("/v1/memory/export", headers=H).json()
        assert got["ready"] is False and got["last"] is None and got["nightly"] is True
        bad = c.patch("/v1/memory/export/settings", headers=H, json={"dir": "相対"})
        assert bad.status_code == 422
        out = tmp_path / "out"
        c.patch("/v1/memory/export/settings", headers=H, json={"dir": str(out)})
        # アプリの DB に記憶を入れる
        env.store = app.state.store
        env.lt, env.graph = app.state.longterm, app.state.graph
        env.remember(["猫が好き"])
        res = c.post("/v1/memory/export", headers=H).json()
        assert res["total"] == 1 and (out / "事実/猫が好き.md").exists()
        # 完全に削除したら、書き出したファイルもすぐ消える
        fid = env.fact_id("猫が好き")
        c.delete(f"/v1/memory/items/fact/{fid}?confirm=yes", headers=H).raise_for_status()
        assert not (out / "事実/猫が好き.md").exists()
        # 書けない場所なら、理由を返して前回の結果にも残す
        (tmp_path / "file").write_text("", encoding="utf-8")
        c.patch("/v1/memory/export/settings", headers=H, json={"dir": str(tmp_path / "file")})
        assert c.post("/v1/memory/export", headers=H).status_code == 409
        assert "error" in c.get("/v1/memory/export", headers=H).json()["last"]
