"""記憶のグラフ 段階6「時間」の検査。

- 「いつから」(valid_from)の形をそろえる。未来・ありえない日付は使わない
- 記憶づくり: 「状況が変わった」(change)と「間違いだった」(replace)を分ける。
  変わったなら古い版は「その日まで正しかった」(valid_to)、間違いなら valid_to は空のまま
- 画面で直す: 「状況が変わった」に印を付けると同じ扱い。「いつから」だけを直すこともできる
- 食い違いの提案の「変わった」: 新しい方を残し、古い方をその日までの版にする
- 詳細の「移り変わり」と、グラフの期間(期間で絞る画面用)
- 思い出し: 事実に「(〜から。以前は「…」)」を添える。間違いだった古い版は添えない
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.memory import graph
from sentinel_core.memory.extractor import parse
from sentinel_core.memory.graph import GraphError, MemoryGraph, normalize_when
from sentinel_core.memory.longterm import (
    Correction,
    Extraction,
    LongTermStore,
    NewFact,
    PendingMessage,
)
from sentinel_core.memory.recall import Recaller, format_block, when_text
from sentinel_core.memory.store import Store, now_iso
from sentinel_core.settings import Settings

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}
STUDY = "マスターは Python を勉強中"
DONE = "マスターは Python を習得した"


def _setup(tmp_path: Path) -> tuple[Store, LongTermStore, MemoryGraph]:
    store = Store(tmp_path / "t.db")
    return store, LongTermStore(store.path), MemoryGraph(store.path)


def _fact(content: str, valid_from: str | None = None, importance: float = 0.6) -> NewFact:
    return NewFact("profile", content, "fact", 0.9, importance, None, [], valid_from=valid_from)


def _save(
    store: Store,
    lt: LongTermStore,
    facts: Sequence[NewFact] = (),
    corrections: Sequence[Correction] = (),
    said: str = "話した",
) -> None:
    sid = store.ensure_session(None, "eva")
    store.add_message(sid, "user", said, character_id="eva")
    pending = lt.pending_messages(sid)
    lt.save_extraction(
        session_id=sid,
        character_id="eva",
        messages=pending,
        result=Extraction(None, list(facts), list(corrections)),
        model="eva",
        started_at="2026-11-30T01:00:00Z",
        duration_ms=1,
    )


def _row(store: Store, content: str) -> dict[str, Any]:
    with closing(sqlite3.connect(store.path)) as c:
        c.row_factory = sqlite3.Row
        row = c.execute("SELECT * FROM facts WHERE content=?", (content,)).fetchone()
        return dict(row)


def _edge_rationale(store: Store, src: str, dst: str) -> str:
    with closing(sqlite3.connect(store.path)) as c:
        return str(
            c.execute(
                "SELECT rationale FROM mem_edges WHERE src=? AND dst=? AND type='supersedes'",
                (src, dst),
            ).fetchone()[0]
        )


# --- 「いつから」の形 ---


def test_normalize_when_keeps_known_precision_and_drops_bad_dates():
    today = date(2026, 11, 30)
    assert normalize_when("2020", today) == "2020"
    assert normalize_when(" 2020-05 ", today) == "2020-05"
    assert normalize_when("2026-11-30", today) == "2026-11-30"
    for bad in ("2026-12-01", "2027", "2020-13", "2020-02-30", "1800", "去年", "2020/05", 2020):
        assert normalize_when(bad, today) is None, bad
    assert when_text("2020") == "2020年" and when_text("2020-05") == "2020年5月"
    assert when_text("2020-05-03") == "2020年5月3日"
    assert graph.day_start("2020") == "2020-01-01" and graph.day_start("2020-05") == "2020-05-01"


def test_parse_reads_valid_from_and_change():
    pending = [
        PendingMessage(1, "m1", "user", "先月から Python を習得した", "2026-11-30T01:00:00Z")
    ]
    text = """{"facts": [
      {"category": "profile", "content": "マスターはギターを弾く", "valid_from": "2019"},
      {"category": "profile", "content": "マスターは猫を飼っている", "valid_from": "2099-01"}
    ], "corrections": [
      {"id": "F1", "action": "change", "new_content": "マスターは Python を習得した",
       "valid_from": "2026-10"},
      {"id": "F2", "action": "change"}
    ]}"""
    result = parse(text, pending, {"F1": "f1", "F2": "f2"})
    assert [f.valid_from for f in result.facts] == ["2019", None]  # 未来の日付は使わない
    # 新しい内容の無い change は捨てる
    assert result.corrections == [
        Correction("f1", "change", "マスターは Python を習得した", valid_from="2026-10")
    ]


# --- 記憶づくり: 変わった / 間違いだった ---


def test_change_correction_closes_old_version(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _save(store, lt, [_fact(STUDY, "2026-04")])
    old = _row(store, STUDY)
    _save(store, lt, [], [Correction(old["id"], "change", DONE, valid_from="2026-10")])

    new = _row(store, DONE)
    old = _row(store, STUDY)
    assert new["valid_from"] == "2026-10" and new["status"] == "active"
    assert old["status"] == "superseded" and old["superseded_by"] == new["id"]
    assert old["valid_to"] == "2026-10" and old["valid_from"] == "2026-04"
    assert "状況が変わった" in _edge_rationale(store, new["id"], old["id"])
    # ノードの期間も行に合わせる
    nodes = {n["label"]: n for n in mg.graph(status="all")["nodes"]}
    assert nodes[STUDY]["valid_to"] == "2026-10" and nodes[DONE]["valid_from"] == "2026-10"


def test_change_without_date_uses_day_of_conversation(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    _save(store, lt, [_fact(STUDY)])
    old = _row(store, STUDY)
    _save(store, lt, [], [Correction(old["id"], "change", DONE)])
    new = _row(store, DONE)
    assert new["valid_from"] is not None and len(new["valid_from"]) == 10  # 会話の日
    assert _row(store, STUDY)["valid_to"] == new["valid_from"]


def test_replace_correction_keeps_start_and_leaves_no_end(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    _save(store, lt, [_fact("マスターは Java を勉強中", "2026-04")])
    old = _row(store, "マスターは Java を勉強中")
    _save(store, lt, [], [Correction(old["id"], "replace", STUDY)])
    assert _row(store, STUDY)["valid_from"] == "2026-04"  # 始まった時期は変わらない
    assert _row(store, "マスターは Java を勉強中")["valid_to"] is None  # 間違いだった


# --- 画面で直す ---


def test_edit_with_changed_flag_and_valid_from_only(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _save(store, lt, [_fact(STUDY, "2026-04")])
    fid = _row(store, STUDY)["id"]

    # 「いつから」だけを直す: 同じ行を直す(版は増えない)
    done = mg.edit("fact", fid, {"valid_from": "2026-03"})
    assert done["item_id"] == fid and _row(store, STUDY)["valid_from"] == "2026-03"

    # 状況が変わった: 新しい版は指定の日から、古い版はその日まで
    done = mg.edit("fact", fid, {"content": DONE, "valid_from": "2026-10"}, changed=True)
    new, old = _row(store, DONE), _row(store, STUDY)
    assert done["item_id"] == new["id"] and new["valid_from"] == "2026-10"
    assert old["valid_to"] == "2026-10" and old["status"] == "superseded"
    assert "状況が変わった" in _edge_rationale(store, new["id"], old["id"])

    # 取り消すと、古い版の「いつまで」も消えて元に戻る
    mg.undo(done["batch_id"])
    old = _row(store, STUDY)
    assert old["status"] == "active" and old["valid_to"] is None


def test_edit_changed_with_empty_valid_from_starts_today(tmp_path: Path):
    """「状況が変わった」で「いつから」を空で送ったら、新しい版は今日から(空で上書きしない)。"""
    store, lt, mg = _setup(tmp_path)
    _save(store, lt, [_fact(STUDY, "2026-04")])
    fid = _row(store, STUDY)["id"]
    mg.edit("fact", fid, {"content": DONE, "valid_from": None}, changed=True)
    today = graph.local_day(now_iso())
    assert _row(store, DONE)["valid_from"] == today
    assert _row(store, STUDY)["valid_to"] == today


def test_edit_without_changed_flag_inherits_start(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _save(store, lt, [_fact("マスターは Pyhton を勉強中", "2026-04")])
    fid = _row(store, "マスターは Pyhton を勉強中")["id"]
    mg.edit("fact", fid, {"content": STUDY})  # 書き間違いを直した
    assert _row(store, STUDY)["valid_from"] == "2026-04"
    assert _row(store, "マスターは Pyhton を勉強中")["valid_to"] is None


def test_edit_api_validates_valid_from(tmp_path: Path):
    settings = Settings.load(data_dir=tmp_path)
    store = Store(settings.db_path)
    lt = LongTermStore(store.path)
    _save(store, lt, [_fact(STUDY)])
    fid = _row(store, STUDY)["id"]
    with TestClient(create_app(settings=settings, token=TOKEN, dev=True)) as c:
        url = f"/v1/memory/items/fact/{fid}"
        assert c.patch(url, headers=H, json={"valid_from": "2099"}).status_code == 422
        assert c.patch(url, headers=H, json={"valid_from": "去年"}).status_code == 422
        assert c.patch(url, headers=H, json={"valid_from": "2025-07"}).status_code == 200
        r = c.patch(url, headers=H, json={"content": DONE, "changed": True})
        assert r.status_code == 200
        detail = c.get(f"/v1/memory/items/fact/{r.json()['item_id']}", headers=H).json()
        assert [v["content"] for v in detail["versions"]] == [STUDY, DONE]
        assert detail["versions"][0]["ended"] == "changed" and detail["versions"][1]["current"]
        # changed だけでは「直す項目」にならない
        assert c.patch(url, headers=H, json={"changed": True}).status_code == 400


# --- 食い違いの提案の「変わった」 ---


def _proposal(store: Store, a: str, b: str, kind: str = "conflict") -> str:
    a_id, b_id = sorted([_row(store, a)["id"], _row(store, b)["id"]])
    with closing(sqlite3.connect(store.path)) as c, c:
        c.execute(
            "INSERT INTO mem_proposals(id,kind,item_type,a_id,b_id,created_at) "
            "VALUES('p1',?,'fact',?,?,'2026-11-30T00:00:00Z')",
            (kind, a_id, b_id),
        )
    return "p1"


def test_conflict_changed_keeps_newer_and_closes_older(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _save(store, lt, [_fact("マスターはコーヒーが苦手", "2024")])
    _save(store, lt, [_fact("マスターはコーヒーが好き")])  # いつからは分からない(覚えた日)
    pid = _proposal(store, "マスターはコーヒーが苦手", "マスターはコーヒーが好き")

    done = mg.decide_proposal(pid, "changed")
    new, old = _row(store, "マスターはコーヒーが好き"), _row(store, "マスターはコーヒーが苦手")
    assert done["item_id"] == new["id"] and new["status"] == "active"
    assert new["valid_from"] is not None  # 覚えた日を「いつから」にした
    assert old["status"] == "superseded" and old["valid_to"] == new["valid_from"]
    assert mg.get_item("fact", new["id"])["item"]["origin"] == "confirmed"

    mg.undo(done["batch_id"])
    old = _row(store, "マスターはコーヒーが苦手")
    assert old["status"] == "active" and old["valid_to"] is None
    assert _row(store, "マスターはコーヒーが好き")["valid_from"] is None
    assert mg.proposals()[0]["status"] == "pending"


def test_changed_only_for_fact_conflicts(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _save(store, lt, [_fact("マスターは紅茶が好き"), _fact("マスターは紅茶をよく飲む")])
    pid = _proposal(store, "マスターは紅茶が好き", "マスターは紅茶をよく飲む", kind="merge")
    with pytest.raises(GraphError):
        mg.decide_proposal(pid, "changed")


# --- 移り変わりとグラフの期間 ---


def test_versions_and_graph_periods(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _save(store, lt, [_fact("マスターは Java を勉強中", "2026-01")])
    java = _row(store, "マスターは Java を勉強中")["id"]
    mg.edit("fact", java, {"content": STUDY})  # 間違いだった
    study = _row(store, STUDY)["id"]
    mg.edit("fact", study, {"content": DONE, "valid_from": "2026-10"}, changed=True)
    done = _row(store, DONE)["id"]

    versions = mg.get_item("fact", done)["versions"]
    assert [v["content"] for v in versions] == ["マスターは Java を勉強中", STUDY, DONE]
    assert [v["ended"] for v in versions] == ["corrected", "changed", None]
    assert mg.get_item("fact", study)["versions"][1]["current"]  # どの版から見ても同じ並び

    nodes = {n["label"]: n for n in mg.graph(status="all")["nodes"]}
    assert nodes[STUDY]["period_from"] == "2026-01-01"
    assert nodes[STUDY]["period_to"] == "2026-10-01" and nodes[STUDY]["on_timeline"]
    assert nodes[DONE]["period_from"] == "2026-10-01" and nodes[DONE]["period_to"] is None
    # 間違いだった版は、期間で絞っても出さない
    assert not nodes["マスターは Java を勉強中"]["on_timeline"]
    # 版が1つなら移り変わりは空
    _save(store, lt, [_fact("マスターは猫を飼っている")])
    assert mg.get_item("fact", _row(store, "マスターは猫を飼っている")["id"])["versions"] == []


# --- 思い出し ---


def test_recall_adds_since_and_previous_version(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _save(store, lt, [_fact(STUDY, "2026-04", importance=0.9)])
    _save(store, lt, [], [Correction(_row(store, STUDY)["id"], "change", DONE, "2026-10")])
    _save(store, lt, [_fact("マスターは Jva を勉強中", importance=0.9)])
    typo = _row(store, "マスターは Jva を勉強中")["id"]
    mg.edit("fact", typo, {"content": "マスターは Java を勉強中"})  # 間違いだった

    result = asyncio.run(Recaller(lt, None).recall(None, "eva"))
    assert result.block is not None
    assert f"{DONE}(2026年10月から。以前は「{STUDY}」)" in result.block
    assert "Jva" not in result.block  # 間違いだった古い版は添えない
    assert "以前は〜" in result.block  # 使い方の決まり


def test_format_block_without_time_is_unchanged():
    block = format_block(
        [{"id": "a", "content": "マスターは猫が好き", "kind": "fact"}], [], date.today()
    )
    assert block is not None and "- マスターは猫が好き\n" in block


def test_migration_adds_columns(tmp_path: Path):
    store = Store(tmp_path / "t.db")
    with closing(sqlite3.connect(store.path)) as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(facts)")}
        assert {"valid_from", "valid_to"} <= cols
        assert c.execute("PRAGMA user_version").fetchone()[0] >= 13
