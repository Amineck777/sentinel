"""記憶のグラフ 段階3(前半)の検査: 人物・組織・場所・概念・目標(もの)。

- 記憶づくりの出力から、ものを読む(崩れた項目・マスター本人・キャラ自身は捨てる)
- 名寄せ: 名前・別名・敬称の違いだけなら同じものにまとめ、新しい呼び方は別名に足す
- 線: 出来事 → もの、事実 → もの(LLM の about か、事実の文に名前が入っているとき)
- 取り消し・直す・忘れる・完全に削除(元の記憶だけにつながるものは一緒に消える)
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.memory.extractor import build_messages, parse
from sentinel_core.memory.graph import ConflictError, MemoryGraph, name_keys
from sentinel_core.memory.longterm import (
    Extraction,
    LongTermStore,
    NewEntity,
    NewEpisode,
    NewFact,
    PendingMessage,
)
from sentinel_core.memory.store import Store
from sentinel_core.settings import Settings

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}


def _setup(tmp_path: Path) -> tuple[Store, LongTermStore, MemoryGraph]:
    store = Store(tmp_path / "t.db")
    return store, LongTermStore(store.path), MemoryGraph(store.path)


def _fact(content: str, about: list[str] | None = None) -> NewFact:
    return NewFact("work", content, "fact", 0.8, 0.5, None, [], about or [])


def _remember(
    store: Store,
    lt: LongTermStore,
    episode: str | None,
    entities: list[NewEntity],
    facts: list[NewFact] | None = None,
) -> dict[str, int]:
    sid = store.ensure_session(None, "eva")
    store.add_message(sid, "user", "話した", character_id="eva")
    store.add_message(sid, "assistant", "はい", character_id="eva")
    pending = lt.pending_messages(sid)
    ids = [m.id for m in pending]
    for f in facts or []:
        f.source_message_ids = ids
    return lt.save_extraction(
        session_id=sid,
        character_id="eva",
        messages=pending,
        result=Extraction(
            episode=NewEpisode(episode, 0.5, ids) if episode else None,
            facts=facts or [],
            entities=entities,
        ),
        model="eva",
        started_at="2026-11-29T01:00:00Z",
        duration_ms=1,
    )


def _db(store: Store) -> sqlite3.Connection:
    c = sqlite3.connect(store.path)
    c.row_factory = sqlite3.Row
    return c


def _entities(store: Store) -> dict[str, dict[str, Any]]:
    """名前 → ノードの行(別名つき)。"""
    with closing(_db(store)) as c:
        out = {}
        for r in c.execute(
            "SELECT * FROM mem_nodes WHERE kind IN ('person','org','place','concept','goal')"
        ):
            row = dict(r)
            row["aliases"] = sorted(
                a[0] for a in c.execute("SELECT alias FROM mem_aliases WHERE node_id=?", (r["id"],))
            )
            out[r["label"]] = row
        return out


def _mentions(store: Store) -> set[tuple[str, str]]:
    """mentions の線を(元の文・名前, 先の文・名前)で。"""
    with closing(_db(store)) as c:
        return {
            (r[0], r[1])
            for r in c.execute(
                "SELECT s.label, d.label FROM mem_edges e JOIN mem_nodes s ON s.id=e.src "
                "JOIN mem_nodes d ON d.id=e.dst WHERE e.type='mentions'"
            )
        }


# --- LLM の出力を読む ---


def test_parse_reads_entities_and_drops_bad_ones():
    pending = [PendingMessage(1, "m1", "user", "田中部長と Python の話", "2026-11-29T01:00:00Z")]
    long_name = "とても長い名前" * 6  # 42文字。名前ではなく文とみなして捨てる
    text = """{"episode": null,
      "facts": [{"content": "マスターは Python を勉強している", "about": ["Python", 3, ""]}],
      "entities": [
        {"name": "田中さん", "kind": "person", "aliases": ["田中部長", "田中さん", 5]},
        {"name": "Python", "kind": "concept"},
        {"name": "Python", "kind": "concept"},
        {"name": "マスター", "kind": "person"},
        {"name": "エヴァ", "kind": "person"},
        {"name": "どこか", "kind": "planet"},
        {"name": "", "kind": "place"},
        {"name": "LONG", "kind": "org"},
        "文字だけ"
      ]}""".replace("LONG", long_name)
    result = parse(text, pending, {}, "エヴァ")
    assert [(e.name, e.kind, e.aliases) for e in result.entities] == [
        ("田中さん", "person", ["田中部長"]),
        ("Python", "concept", []),
    ]
    assert result.facts[0].about == ["Python"]


def test_prompt_lists_known_entities(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    _remember(store, lt, "話", [NewEntity("Python", "concept"), NewEntity("京都", "place")])
    pending = [PendingMessage(1, "m1", "user", "やあ", "2026-11-29T01:00:00Z")]
    messages, _ = build_messages(pending, [], "エヴァ", known_entities=lt.known_entity_names())
    assert "## すでに知っているもの\n" in messages[1]["content"]
    assert "Python" in messages[1]["content"] and "京都" in messages[1]["content"]


def test_name_keys_ignore_width_case_spaces_and_honorifics():
    assert name_keys("Ｐｙｔｈｏｎ ", "concept") == {"python"}
    assert name_keys("田中さん", "person") == {"田中さん", "田中"}
    assert name_keys("田中さん", "concept") == {"田中さん"}  # 敬称を外すのは人物だけ
    assert name_keys("さん", "person") == {"さん"}  # 敬称だけの名前は削らない


# --- 保存と名寄せ ---


def test_entities_are_saved_merged_by_name_and_linked(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    counts = _remember(
        store,
        lt,
        "田中さんと Python の話をした",
        [NewEntity("田中さん", "person"), NewEntity("Python", "concept")],
        [
            _fact("マスターの上司は田中さん"),  # 文に名前が入っている
            _fact("マスターは新しい言語を勉強中", about=["Python"]),  # LLM が about に挙げた
            _fact("マスターは朝が苦手"),  # どちらにも触れない
        ],
    )
    assert counts["entities"] == 2
    ents = _entities(store)
    assert ents["田中さん"]["kind"] == "person" and ents["田中さん"]["origin"] == "extracted"
    assert {
        ("田中さんと Python の話をした", "田中さん"),
        ("田中さんと Python の話をした", "Python"),
        ("マスターの上司は田中さん", "田中さん"),
        ("マスターは新しい言語を勉強中", "Python"),
    } <= _mentions(store)
    assert not any(src == "マスターは朝が苦手" for src, _ in _mentions(store))

    # 2回目: 敬称違い・全角・別名つきでも同じものにまとめ、新しい呼び方を別名に足す
    counts = _remember(
        store,
        lt,
        "田中部長に褒められた",
        [NewEntity("田中", "person", ["田中部長"]), NewEntity("ｐｙｔｈｏｎ", "concept")],
    )
    assert counts["entities"] == 0
    ents = _entities(store)
    assert set(ents) == {"田中さん", "Python"}
    assert ents["田中さん"]["aliases"] == ["田中部長"]  # 「田中」は敬称違いなので足さない
    assert ents["田中さん"]["importance"] > 0.4  # 何度も出たものは大きく
    assert ("田中部長に褒められた", "田中さん") in _mentions(store)


def test_undo_extraction_removes_entities_and_conflicts_follow_newer_changes(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, "田中さんの話", [NewEntity("田中さん", "person")])
    _remember(store, lt, "田中部長の話", [NewEntity("田中さん", "person", ["田中部長"])])
    first, second = [b["batch_id"] for b in reversed(g.changes())]

    # 後の記憶づくりで別名が増えたので、先の記憶づくりだけを取り消すことはできない
    try:
        g.undo(first)
        raise AssertionError("ConflictError になるはず")
    except ConflictError:
        pass
    g.undo(second)
    assert _entities(store)["田中さん"]["aliases"] == []
    g.undo(first)
    assert _entities(store) == {}


def test_undo_removes_edges_from_later_changes_and_undo_again_restores(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, "Python の話", [NewEntity("Python", "concept")])
    _remember(store, lt, "また Python の話", [NewEntity("Python", "concept")])  # 別名は増えない
    first = g.changes()[-1]["batch_id"]
    undo = g.undo(first)
    # 先に作ったものを消すと、後の記憶づくりが張った線も外れる(端の無い線を残さない)
    assert _entities(store) == {}
    with closing(_db(store)) as c:
        dangling = c.execute(
            "SELECT COUNT(*) FROM mem_edges e WHERE NOT EXISTS "
            "(SELECT 1 FROM mem_nodes n WHERE n.id=e.src) OR NOT EXISTS "
            "(SELECT 1 FROM mem_nodes n WHERE n.id=e.dst)"
        ).fetchone()[0]
    assert dangling == 0
    # 取り消しを取り消すと、ものも線も戻る
    g.undo(undo["batch_id"])
    assert ("また Python の話", "Python") in _mentions(store)


def test_edit_forget_and_rementioned_forgotten_entity(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, "鈴木さんの話", [NewEntity("鈴木さん", "person")])
    nid = _entities(store)["鈴木さん"]["id"]
    done = g.edit("entity", nid, {"label": "鈴木先生", "aliases": ["鈴木さん", "鈴木先生", " "]})
    ent = _entities(store)["鈴木先生"]
    assert ent["aliases"] == ["鈴木さん"] and ent["origin"] == "confirmed"
    g.undo(done["batch_id"])
    ent = _entities(store)["鈴木さん"]
    assert ent["aliases"] == [] and ent["origin"] == "extracted"

    # 忘れたものは、また話に出ても作り直さない(忘れたまま、その会話とはつながる)
    g.set_status("entity", nid, "forgotten")
    counts = _remember(store, lt, "また鈴木さんの話", [NewEntity("鈴木さん", "person")])
    assert counts["entities"] == 0
    assert _entities(store)["鈴木さん"]["status"] == "forgotten"
    assert g.graph()["total"] == 2  # 出来事2つだけ(忘れたものは描かない)

    g.confirm("entity", nid)
    assert _entities(store)["鈴木さん"]["origin"] == "confirmed"
    assert [i["label"] for i in g.list_items("entity", "forgotten")] == ["鈴木さん"]


def test_purge_removes_entities_only_linked_to_purged_memory(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, "佐藤さんと京都の話", [NewEntity("佐藤さん", "person")])
    _remember(
        store, lt, "京都旅行の計画", [NewEntity("京都", "place")], [_fact("マスターは京都が好き")]
    )
    with closing(_db(store)) as c:
        ep = c.execute("SELECT id FROM episodes WHERE summary='佐藤さんと京都の話'").fetchone()[0]
    preview = g.purge_preview("episode", ep)
    assert {i["text"] for i in preview["items"]} == {"佐藤さんと京都の話", "佐藤さん"}
    g.purge("episode", ep)
    assert set(_entities(store)) == {"京都"}  # ほかの記憶ともつながるものは残る
    with closing(_db(store)) as c:
        kinds = {r[0] for r in c.execute("SELECT item_type FROM mem_deletions")}
    assert kinds == {"episode", "entity"}

    # もの自体を完全に削除する
    g.purge("entity", _entities(store)["京都"]["id"])
    assert _entities(store) == {}
    assert _mentions(store) == {("京都旅行の計画", "マスターは京都が好き")}


def test_reconcile_keeps_entities(tmp_path: Path):
    store, lt, g = _setup(tmp_path)
    _remember(store, lt, "Rust の話", [NewEntity("Rust", "concept")])
    assert g.reconcile() == {"fixed": 0, "removed": 0}
    assert set(_entities(store)) == {"Rust"}


# --- API ---


def test_entity_api_list_edit_and_graph(tmp_path: Path):
    settings = Settings.load(data_dir=tmp_path)
    store = Store(settings.db_path)
    lt = LongTermStore(store.path)
    _remember(store, lt, "田中さんの話", [NewEntity("田中さん", "person", ["田中部長"])])
    nid = _entities(store)["田中さん"]["id"]
    app = create_app(settings=settings, token=TOKEN, dev=True)
    with TestClient(app) as c:
        items = c.get("/v1/memory/items?type=entity", headers=H).json()["items"]
        assert [(i["label"], i["kind"], i["aliases"], i["degree"]) for i in items] == [
            ("田中さん", "person", ["田中部長"], 1)
        ]
        detail = c.get(f"/v1/memory/items/entity/{nid}", headers=H).json()
        assert detail["item"]["aliases"] == ["田中部長"]
        assert detail["edges"][0]["src_kind"] == "episode"

        url = f"/v1/memory/items/entity/{nid}"
        assert c.patch(url, headers=H, json={"kind": "planet"}).status_code == 422
        assert c.patch(url, headers=H, json={"label": " "}).status_code == 422
        assert c.patch(url, headers=H, json={"content": "x"}).status_code == 400
        assert c.patch(url, headers=H, json={"kind": "org"}).status_code == 200
        assert c.get("/v1/memory/items?type=nope", headers=H).status_code == 400

        nodes = {n["label"]: n for n in c.get("/v1/graph", headers=H).json()["nodes"]}
        assert nodes["田中さん"]["kind"] == "org"
        assert nodes["田中さん"]["aliases"] == ["田中部長"]
