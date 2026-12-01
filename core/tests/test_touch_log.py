"""触れ合いの記録と記憶への残し方(アバターに触れる機能。ADR 0120 の PR4)のテスト。

- POST /v1/touch で touch_log に1回ずつ書く
- 前の日の分を1日1件の出来事にまとめる(記憶のグラフのノード・検索の索引も作る)。2回目は作らない
- 古いまとめ済みの行は消す
- 今日の1行を会話の system に入れる(人格 → 内面メモ → 触れ合い → 記憶 の並び)
- 歯車の設定: llm=false なら LLM の一言を作らない
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from test_touch import _client, _touch, _write_pack

from sentinel_core.touch.log import TouchLog, day_summary


def _db(c: TestClient) -> Path:
    return c.app.state.touch._db_path  # type: ignore[attr-defined,no-any-return]


def _rows(db: Path, sql: str, *args: object) -> list[sqlite3.Row]:
    with sqlite3.connect(db) as c:
        c.row_factory = sqlite3.Row
        return c.execute(sql, args).fetchall()


def test_touch_is_logged(tmp_path: Path):
    _write_pack(tmp_path)
    with _client(tmp_path) as c:
        _touch(c, "head", "stroke", strokes=6)
        _touch(c, "chest")
        rows = _rows(_db(c), "SELECT part, gesture, strokes, stage FROM touch_log ORDER BY id")
    assert [tuple(r) for r in rows] == [
        ("head", "stroke", 6, "normal"),
        ("chest", "tap", 0, "normal"),
    ]


def test_past_day_becomes_one_episode_with_graph_node(tmp_path: Path):
    _write_pack(tmp_path)
    with _client(tmp_path) as c:
        _touch(c, "head", "stroke", strokes=6)
        _touch(c, "head", "hold")
        _touch(c, "face")
        db = _db(c)
    # 次の日になったことにして、まとめる
    tomorrow = datetime.now().astimezone() + timedelta(days=1)
    tl = TouchLog(db, now=lambda: tomorrow)
    assert tl.summarize_past("eva") == 1
    assert tl.summarize_past("eva") == 0  # 同じ日の2回目は何もしない
    assert TouchLog(db, now=lambda: tomorrow).summarize_past("eva") == 0  # まとめ済み

    eps = _rows(db, "SELECT * FROM episodes WHERE session_id='touch'")
    assert len(eps) == 1
    ep = eps[0]
    assert ep["character_id"] == "eva"
    assert ep["importance"] == 0.2
    assert "頭を2回撫でられ(あわせて3往復)" in ep["summary"]
    assert "頬を1回つつかれた" in ep["summary"]
    # 記憶のグラフと検索の索引にもつながる(思い出せる・たどれる)
    assert _rows(db, "SELECT id FROM mem_nodes WHERE id=?", ep["id"])
    assert _rows(db, "SELECT item_id FROM memory_fts WHERE item_id=?", ep["id"])
    assert all(r["summarized"] == 1 for r in _rows(db, "SELECT summarized FROM touch_log"))


def test_old_summarized_rows_are_deleted(tmp_path: Path):
    _write_pack(tmp_path)
    with _client(tmp_path) as c:
        _touch(c, "hand")
        db = _db(c)
    later = datetime.now().astimezone() + timedelta(days=40)
    TouchLog(db, keep_days=30, now=lambda: later).summarize_past("eva")
    assert _rows(db, "SELECT id FROM touch_log") == []
    assert len(_rows(db, "SELECT id FROM episodes WHERE session_id='touch'")) == 1


def test_day_summary_mentions_too_much_tapping():
    rows = [
        {"part": "face", "gesture": "tap", "strokes": 0, "stage": s} for s in ("normal", "enough")
    ]
    text = day_summary("2026-12-01", rows)  # type: ignore[arg-type]
    assert text.startswith("12月1日、マスターがアバターの私に触れてきた。頬を2回つつかれた。")
    assert "少し困った" in text


def test_today_note_goes_into_system_after_inner_memo(tmp_path: Path):
    _write_pack(tmp_path)
    with _client(tmp_path) as c:
        chat = c.app.state.chat  # type: ignore[attr-defined]
        assert chat._touch_note() is None  # まだ触れていない日は入れない
        _touch(c, "head", "stroke", strokes=4)
        note = chat._touch_note()
        assert note is not None and "頭を1回撫でられ" in note
        system = chat._with_touch("人格。\n\n記憶。", "人格。")
        assert system == "人格。\n\n" + note + "\n\n記憶。"


def test_llm_flag_off_skips_llm_line(tmp_path: Path):
    _write_pack(tmp_path)
    with _client(tmp_path, extra="touch:\n  llm_probability: 1\n") as c:
        r = _touch(c, "head", llm=False)
    assert r["line"] == "はい、マスター。お呼びでしょうか"
    assert r["llm_pending"] is False
