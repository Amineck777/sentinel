"""記憶のグラフ 段階5(前半)の検査: 記憶の整理係と提案。

- LLM の答えを寛容に読む(ものの「食い違い」・範囲外の番号は捨てる)
- 候補: 意味の近い事実の組、名前が含まれ合う同じ種類のもの。聞いた組は二度と聞かない
- 承認すると片方を古い版にする(ものは別名とつながりを移す)。取り消すと提案は未決に戻る
- 却下・保留・戻す。提案のあとで変わった記憶は承認できない
- チャット中は動かない。自動のときは前回から時間が空いていないと動かない
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.character.registry import CharacterRegistry
from sentinel_core.memory.graph import GraphError, MemoryGraph
from sentinel_core.memory.longterm import (
    Extraction,
    LongTermStore,
    NewEntity,
    NewEpisode,
    NewFact,
)
from sentinel_core.memory.organizer import Candidate, OrganizeError, Organizer, parse
from sentinel_core.memory.scheduler import MemoryScheduler
from sentinel_core.memory.store import Store
from sentinel_core.settings import Settings

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}

TOPICS = (("コーヒー",), ("猫",), ("Python",))
LIKE = "マスターはコーヒーが好き"
HATE = "マスターはコーヒーが苦手"
CAT = "マスターは猫を飼っている"


class TopicEmbedder:
    """話題ごとの向き。同じ話題の文は近く(長さで少しずれる)、違う話題は遠い。"""

    model = "topic-embed"

    async def embed(
        self, texts: Sequence[str], query: bool = False, timeout: float | None = None
    ) -> list[list[float]]:
        return [
            [1.0 if any(w in t for w in ws) else 0.0 for ws in TOPICS] + [0.2 + 0.01 * len(t)]
            for t in texts
        ]


class JudgeLLM:
    """整理の判断に、決まった答えを返す LLM。聞かれた組の文を覚えておく。"""

    def __init__(self, answer: Any = None) -> None:
        self.answer = answer
        self.asked: list[list[str]] = []

    async def complete_json(self, messages: list[dict[str, str]], model: str | None = None) -> str:
        self.asked.append([ln for ln in messages[1]["content"].splitlines() if "A: " in ln])
        if self.answer is None:
            return json.dumps(
                {
                    "results": [
                        {"pair": 1, "verdict": "conflict", "keep": "B", "reason": "好みが変わった"}
                    ]
                },
                ensure_ascii=False,
            )
        return self.answer if isinstance(self.answer, str) else json.dumps(self.answer)


def _setup(tmp_path: Path) -> tuple[Store, LongTermStore, MemoryGraph]:
    store = Store(tmp_path / "t.db")
    return store, LongTermStore(store.path), MemoryGraph(store.path)


def _remember(
    store: Store,
    lt: LongTermStore,
    facts: Sequence[str | NewFact] = (),
    entities: Sequence[NewEntity] = (),
    episode: str | None = None,
) -> None:
    sid = store.ensure_session(None, "eva")
    store.add_message(sid, "user", "話した", character_id="eva")
    store.add_message(sid, "assistant", "はい", character_id="eva")
    pending = lt.pending_messages(sid)
    ids = [m.id for m in pending]
    lt.save_extraction(
        session_id=sid,
        character_id="eva",
        messages=pending,
        result=Extraction(
            episode=NewEpisode(episode, 0.5, ids) if episode else None,
            facts=[
                f
                if isinstance(f, NewFact)
                else NewFact("preference", f, "fact", 0.8, 0.5, None, ids)
                for f in facts
            ],
            entities=list(entities),
        ),
        model="eva",
        started_at="2026-11-29T01:00:00Z",
        duration_ms=1,
    )


def _index(store: Store, lt: LongTermStore) -> MemoryScheduler:
    sched = MemoryScheduler(
        lt,
        object(),  # type: ignore[arg-type]  # LLM は使わない
        CharacterRegistry(store.path.parent / "characters"),
        "base",
        startup_delay_seconds=-1,
        embedder=TopicEmbedder(),
        dedup_max_distance=0,  # 言い換えの自動のまとめを切る(整理係の候補を残すため)
        similar_max_distance=0,
        infer_nodes_per_run=0,
    )
    asyncio.run(sched.index_embeddings())
    return sched


def _organizer(store: Store, lt: LongTermStore, llm: Any, **kw: Any) -> Organizer:
    sched = _index(store, lt)
    return Organizer(
        store.path,
        lt,
        llm,
        lock=sched.lock,
        embed_model=lambda: "topic-embed",
        default_model="eva",
        **kw,
    )


def _node(store: Store, label: str) -> str:
    with closing(sqlite3.connect(store.path)) as c:
        return str(c.execute("SELECT id FROM mem_nodes WHERE label=?", (label,)).fetchone()[0])


def _status(store: Store, label: str) -> str:
    with closing(sqlite3.connect(store.path)) as c:
        return str(c.execute("SELECT status FROM mem_nodes WHERE label=?", (label,)).fetchone()[0])


# --- 答えを読む ---


def test_parse_keeps_usable_verdicts():
    cands = [
        Candidate("fact", "a1", "A", "b1", "B", "事実", 0.1),
        Candidate("entity", "a2", "A", "b2", "B", "人物", None),
        Candidate("entity", "a3", "A", "b3", "B", "人物", None),
    ]
    text = """```json
    {"results": [
      {"pair": 1, "verdict": "conflict", "keep": "B", "reason": "新しい方"},
      {"pair": 2, "verdict": "same"},
      {"pair": 3, "verdict": "conflict"},
      {"pair": 9, "verdict": "same"},
      {"pair": 1, "verdict": "same"}
    ]}```"""
    out = parse(text, cands)
    assert {i: (v.kind, v.keep_id) for i, v in out.items()} == {
        0: ("conflict", "b1"),
        1: ("merge", "a2"),  # keep が無ければ A を残す
    }
    assert out[1].reason == "AI の判断"
    with pytest.raises(OrganizeError):
        parse("わかりません", cands)


# --- 候補と提案づくり ---


def test_candidates_and_each_pair_is_asked_once(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _remember(store, lt, [LIKE, CAT])
    _remember(store, lt, [HATE])
    _remember(
        store, lt, entities=[NewEntity("田中さん", "person"), NewEntity("田中課長", "person")]
    )
    org = _organizer(store, lt, JudgeLLM())

    cands = org.candidates()
    kinds = sorted((c.item_type, c.label) for c in cands)
    assert ("fact", "事実・好み") in kinds and ("entity", "人物") in kinds
    assert not any(CAT in c.a_text + c.b_text for c in cands)  # 話題の遠い事実は組にしない

    result = asyncio.run(org.run("manual"))
    assert result["status"] == "done" and result["counts"]["pairs"] == len(cands)
    [p] = mg.proposals()
    assert p["kind"] == "conflict" and p["status"] == "pending"
    assert p["reason"] == "好みが変わった" and p["a"]["text"] and p["b"]["text"]

    # もう一度動かしても、聞いた組(何もなしの組も)は聞かない
    llm2 = JudgeLLM({"results": []})
    org2 = _organizer(store, lt, llm2)
    assert asyncio.run(org2.run("manual"))["counts"]["pairs"] == 0
    assert llm2.asked == []
    assert [r["status"] for r in org2.runs()] == ["done", "done"]


async def _max_loop_lag(job: Any) -> float:
    """job を待つあいだ、イベントループが何秒止まったか(いちばん長い停止)を測る。

    5 ミリ秒ごとに起きる小さなタスクを横で走らせ、予定より遅れて起きた分の最大を返す。
    """
    stop = asyncio.Event()
    worst = 0.0

    async def ticker() -> None:
        nonlocal worst
        loop = asyncio.get_running_loop()
        while not stop.is_set():
            t = loop.time()
            await asyncio.sleep(0.005)
            worst = max(worst, loop.time() - t - 0.005)

    tick = asyncio.create_task(ticker())
    await asyncio.sleep(0.01)
    await job
    stop.set()
    await tick
    return worst


def test_heavy_steps_do_not_block_the_event_loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """整理の重い段(候補探し)と、埋め込みの線張りは別のスレッドで動く(健康診断 H1)。

    記憶が数千件になると候補探しは数十秒かかる(scripts/bench_memory.py)。そのあいだ
    イベントループが止まると、返事・声・WebSocket が止まる。重い段を 0.3 秒の眠りに差し替えて、
    ループが 0.15 秒以上止まらないことを確かめる。
    """
    import time

    store, lt, _ = _setup(tmp_path)
    _remember(store, lt, [LIKE])
    org = _organizer(store, lt, JudgeLLM({"results": []}))

    def slow_candidates() -> list[Candidate]:
        time.sleep(0.3)
        return []

    monkeypatch.setattr(org, "candidates", slow_candidates)
    lag = asyncio.run(_max_loop_lag(org.run("manual")))
    assert lag < 0.15

    # 埋め込みの保存と「意味が近い」線張り(記憶づくりの後半)も同じ
    _remember(store, lt, [CAT])
    sched = MemoryScheduler(
        lt,
        object(),  # type: ignore[arg-type]  # LLM は使わない
        CharacterRegistry(store.path.parent / "characters"),
        "base",
        startup_delay_seconds=-1,
        embedder=TopicEmbedder(),
        infer_nodes_per_run=0,
    )

    def slow_link(model: str) -> int:
        time.sleep(0.3)
        return 0

    monkeypatch.setattr(sched, "_link_similar", slow_link)
    lag = asyncio.run(_max_loop_lag(sched.index_embeddings()))
    assert lag < 0.15


def test_idle_trigger_waits_for_interval_and_busy_chat(tmp_path: Path):
    store, lt, _ = _setup(tmp_path)
    _remember(store, lt, [LIKE, HATE])
    org = _organizer(store, lt, JudgeLLM(), interval_hours=20)
    assert asyncio.run(org.run("idle"))["status"] == "done"
    assert asyncio.run(org.run("idle")) == {"status": "skipped", "reason": "not_due"}
    busy = _organizer(store, lt, JudgeLLM(), is_busy=lambda: True)
    assert asyncio.run(busy.run("manual"))["reason"] == "busy"
    off = _organizer(store, lt, JudgeLLM(), enabled=False)
    assert asyncio.run(off.run("idle"))["reason"] == "disabled"


# --- 提案を決める ---


def test_approve_conflict_supersedes_and_undo_reopens(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _remember(store, lt, [LIKE])
    _remember(store, lt, [HATE])
    asyncio.run(_organizer(store, lt, JudgeLLM()).run("manual"))
    [p] = mg.proposals()
    keep = "keep_b" if p["keep_id"] == p["b_id"] else "keep_a"
    kept_text = p["b"]["text"] if keep == "keep_b" else p["a"]["text"]
    dropped_text = p["a"]["text"] if keep == "keep_b" else p["b"]["text"]

    done = mg.decide_proposal(p["id"], keep)
    assert _status(store, kept_text) == "active" and _status(store, dropped_text) == "superseded"
    assert mg.get_item("fact", done["item_id"])["item"]["origin"] == "confirmed"
    assert mg.proposals("decided")[0]["status"] == "approved"
    with pytest.raises(GraphError):
        mg.decide_proposal(p["id"], "keep_a")  # 決めたものは、先に戻す

    # 変更の記録から取り消すと、記憶も提案も元に戻る
    mg.undo(done["batch_id"])
    assert _status(store, dropped_text) == "active"
    assert mg.proposals()[0]["status"] == "pending"

    # 戻す(reopen)でも同じ
    mg.decide_proposal(p["id"], keep)
    mg.reopen_proposal(p["id"])
    assert _status(store, dropped_text) == "active" and mg.proposals()[0]["status"] == "pending"


def test_merge_entities_moves_aliases_and_edges(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    boss = NewFact("work", "マスターは上司に資料を頼まれた", "fact", 0.8, 0.5, None, [])
    boss.about = ["田中課長"]
    _remember(
        store,
        lt,
        [boss],
        [NewEntity("田中さん", "person"), NewEntity("田中課長", "person", ["課長"])],
    )
    answer = {"results": [{"pair": 1, "verdict": "same", "keep": "A", "reason": "同じ人"}]}
    org = _organizer(store, lt, JudgeLLM(answer), fact_max_distance=0)
    asyncio.run(org.run("manual"))
    [p] = mg.proposals()
    assert p["kind"] == "merge" and p["item_type"] == "entity"
    tanaka, kacho = _node(store, "田中さん"), _node(store, "田中課長")
    keep = "keep_a" if p["a_id"] == tanaka else "keep_b"

    done = mg.decide_proposal(p["id"], keep)
    item = mg.get_item("entity", tanaka)
    assert set(item["item"]["aliases"]) >= {"田中課長", "課長"}
    fact = _node(store, boss.content)
    assert any(e["src"] == fact and e["dst"] == tanaka for e in item["edges"])  # 線が移った
    assert _status(store, "田中課長") == "superseded"

    mg.undo(done["batch_id"])
    assert _status(store, "田中課長") == "active"
    assert mg.get_item("entity", tanaka)["item"]["aliases"] == []
    assert any(e["src"] == fact for e in mg.get_item("entity", kacho)["edges"])


def test_reject_hold_and_changed_items(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _remember(store, lt, [LIKE])
    _remember(store, lt, [HATE])
    asyncio.run(_organizer(store, lt, JudgeLLM()).run("manual"))
    [p] = mg.proposals()
    assert mg.decide_proposal(p["id"], "hold")["status"] == "held"
    assert mg.proposals("open")[0]["status"] == "held"  # 保留は未決の一覧に残る
    mg.decide_proposal(p["id"], "reject")
    assert mg.proposals("open") == [] and mg.proposals("decided")[0]["status"] == "rejected"
    mg.reopen_proposal(p["id"])

    # 提案のあとで片方を忘れたら、承認できない(却下で閉じる)
    mg.set_status("fact", p["a_id"], "forgotten")
    with pytest.raises(GraphError):
        mg.decide_proposal(p["id"], "keep_a")
    assert mg.proposals()[0]["a"]["status"] == "forgotten"
    with pytest.raises(GraphError):
        mg.decide_proposal(p["id"], "merge")


def test_purge_and_rebuild_remove_proposals(tmp_path: Path):
    store, lt, mg = _setup(tmp_path)
    _remember(store, lt, [LIKE])
    _remember(store, lt, [HATE])
    asyncio.run(_organizer(store, lt, JudgeLLM()).run("manual"))
    [p] = mg.proposals()
    mg.purge("fact", p["a_id"])
    assert mg.proposals("all") == []
    assert "mem_proposals" in lt.reset_derived()  # 作り直しでも消える


# --- API ---


def test_proposals_api(tmp_path: Path):
    settings = Settings.load(data_dir=tmp_path)
    store = Store(settings.db_path)
    lt = LongTermStore(store.path)
    _remember(store, lt, [LIKE])
    _remember(store, lt, [HATE])
    app = create_app(
        settings=settings, token=TOKEN, dev=True, llm=JudgeLLM(), embedder=TopicEmbedder()
    )
    app.state.memory._dedup_max_distance = 0  # 言い換えの自動のまとめを切る
    asyncio.run(app.state.memory.index_embeddings())
    with TestClient(app) as c:
        r = c.post("/v1/memory/organize", headers=H).json()
        assert r["status"] == "done" and r["counts"]["conflict"] == 1
        status = c.get("/v1/memory/organize", headers=H).json()
        assert status["running"] is False and status["runs"][0]["trigger"] == "manual"
        [p] = c.get("/v1/memory/proposals", headers=H).json()["proposals"]
        bad = c.post(f"/v1/memory/proposals/{p['id']}/decide", headers=H, json={"action": "x"})
        assert bad.status_code == 400
        done = c.post(
            f"/v1/memory/proposals/{p['id']}/decide", headers=H, json={"action": "keep_a"}
        ).json()
        assert done["status"] == "approved" and done["batch_id"]
        assert c.post(f"/v1/memory/proposals/{p['id']}/reopen", headers=H).status_code == 200
        assert c.post("/v1/memory/proposals/nope/reopen", headers=H).status_code == 404
        assert c.get("/v1/memory/proposals?which=bad", headers=H).status_code == 400
