"""思い出す仕組み(ADR 0116 の PR3)の検査。

- 意味の検索: 言い換え(「晩ごはん」と「夕食」)でも見つかる。sqlite-vec が無くても同じ結果
- 埋め込みづくり: まだ無い記憶にだけ作る。意味がほぼ同じ事実は1つにまとめる
- 思い出す: 固定枠・期限切れ・短期記憶との重なり・挨拶・意味の検索の失敗
- 会話への組み込み: system の後ろに足す。人格の指紋は変えない。model モードでは足さない
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.character.registry import CharacterRegistry
from sentinel_core.db import Store
from sentinel_core.memory.embedder import EmbedError, ollama_base
from sentinel_core.memory.longterm import (
    Extraction,
    LongTermStore,
    NewEpisode,
    NewFact,
    cosine_distance,
    topic_terms,
)
from sentinel_core.memory.recall import Recaller, relative_day
from sentinel_core.memory.scheduler import MemoryScheduler
from sentinel_core.settings import Settings

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}

# 偽物の埋め込み: 「話題」ごとに1つの次元。文にその話題の言葉があれば 1。
# 同じ話題の言い換えどうしは同じ向き(距離 0)、話題が違えば直角(距離 1)になる
TOPICS = [
    ("夕食", "晩ごはん", "晩御飯", "ご飯"),
    ("猫",),
    ("犬",),
    ("仕事", "残業", "会社"),
    ("映画",),
    ("歯医者",),
    ("名前", "太郎"),
    ("コーヒー",),
    ("甘い",),
]


class FakeEmbedder:
    model = "fake-embed"

    def __init__(self) -> None:
        self.calls = 0
        self.fail = False

    async def embed(
        self, texts: Sequence[str], *, query: bool = False, timeout: float | None = None
    ) -> list[list[float]]:
        self.calls += 1
        if self.fail:
            raise EmbedError("偽物の失敗")
        return [
            [1.0 if any(w in t for w in words) else 0.0 for words in TOPICS] + [0.01] for t in texts
        ]


def _setup(tmp_path: Path) -> tuple[Store, LongTermStore]:
    store = Store(tmp_path / "t.db")
    return store, LongTermStore(store.path)


def _fact(content: str, **kw: Any) -> NewFact:
    base: dict[str, Any] = {
        "category": "preference",
        "content": content,
        "kind": "fact",
        "confidence": 0.9,
        "importance": 0.5,
        "expires_at": None,
        "source_message_ids": [],
    }
    base.update(kw)
    return NewFact(**base)


def _remember(
    store: Store,
    lt: LongTermStore,
    char: str | None,
    facts: list[NewFact],
    episode: str | None = None,
) -> str:
    """会話を1つ作り、その記憶として facts と出来事を保存する。セッション ID を返す。"""
    sid = store.ensure_session(None, char)
    store.add_message(sid, "user", "話した", character_id=char)
    store.add_message(sid, "assistant", "はい", character_id=char)
    pending = lt.pending_messages(sid)
    ep = NewEpisode(episode, 0.5, [m.id for m in pending]) if episode else None
    lt.save_extraction(
        session_id=sid,
        character_id=char,
        messages=pending,
        result=Extraction(episode=ep, facts=facts),
        model="eva",
        started_at="2026-11-29T01:00:00Z",
        duration_ms=1,
    )
    return sid


def _index(store: Store, lt: LongTermStore, emb: FakeEmbedder, **kw: Any) -> tuple[int, int]:
    sched = MemoryScheduler(
        lt,
        object(),  # type: ignore[arg-type]  # LLM は使わない
        CharacterRegistry(store.path.parent / "characters"),
        "base",
        startup_delay_seconds=-1,
        embedder=emb,
        **kw,
    )
    return asyncio.run(sched.index_embeddings())


# --- 意味の検索 ---


def test_vector_search_finds_paraphrase_and_respects_characters(tmp_path: Path):
    store, lt = _setup(tmp_path)
    _remember(store, lt, "eva", [_fact("マスターは夕食を軽めにしている")], "エヴァと映画の話をした")
    _remember(store, lt, "other", [], "別のキャラと映画の話をした")
    emb = FakeEmbedder()
    assert _index(store, lt, emb) == (3, 0)
    [qvec] = asyncio.run(emb.embed(["晩ごはん何にしよう"], query=True))
    # キーワードでは見つからない言い換えでも、意味の検索なら見つかる
    assert lt.search_keyword("晩ごはん何にしよう", "eva") == []
    hits = lt.search_vector(qvec, emb.model, "eva", max_distance=0.5)
    assert [h.text for h in hits] == ["マスターは夕食を軽めにしている"]
    # 出来事は、そのキャラのものだけ
    [mvec] = asyncio.run(emb.embed(["映画"], query=True))
    texts = [h.text for h in lt.search_vector(mvec, emb.model, "eva", max_distance=0.5)]
    assert texts == ["エヴァと映画の話をした"]
    assert lt.search_vector(mvec, emb.model, "eva", max_distance=0.5, episodes=False) == []
    # 別のモデルで作った埋め込みは使わない(数字の並びの意味が違うため)
    assert lt.search_vector(qvec, "other-model", "eva") == []


def test_python_fallback_matches_sqlite_vec(tmp_path: Path):
    store, lt = _setup(tmp_path)
    _remember(store, lt, None, [_fact("マスターは猫を飼っている"), _fact("マスターは残業が多い")])
    emb = FakeEmbedder()
    _index(store, lt, emb)
    [qvec] = asyncio.run(emb.embed(["会社の話"], query=True))
    with_vec = lt.search_vector(qvec, emb.model, None)
    assert lt._vec_ok is True  # このテスト環境では sqlite-vec を読み込める
    lt._vec_ok = False  # 読み込めない環境のふり
    without = lt.search_vector(qvec, emb.model, None)
    assert [h.item_id for h in with_vec] == [h.item_id for h in without]
    assert [round(h.score, 4) for h in with_vec] == [round(h.score, 4) for h in without]
    assert with_vec[0].text == "マスターは残業が多い"


def test_cosine_distance_basics():
    assert cosine_distance([1, 0], [1, 0]) == 0
    assert round(cosine_distance([1, 0], [0, 1]), 6) == 1
    assert cosine_distance([0, 0], [1, 0]) == 1  # 長さ 0 は「似ていない」扱い


# --- 埋め込みづくり ---


def test_index_embeds_only_missing_and_merges_paraphrased_facts(tmp_path: Path):
    store, lt = _setup(tmp_path)
    _remember(store, lt, None, [_fact("マスターは夕食を軽めにしている")])
    emb = FakeEmbedder()
    assert _index(store, lt, emb) == (1, 0)
    assert _index(store, lt, emb) == (0, 0)  # 2回目は作るものが無い
    # 言い換え(3文字の窓では別の文)。新しい方を古い方へまとめる
    _remember(
        store,
        lt,
        None,
        [_fact("マスターは晩ごはんを少なめにすることが多い"), _fact("マスターは犬が好き")],
    )
    assert len(lt.list_facts()) == 3
    assert _index(store, lt, emb) == (1, 1)
    facts = {f["content"]: f for f in lt.list_facts(include_inactive=True)}
    dup = facts["マスターは晩ごはんを少なめにすることが多い"]
    assert dup["status"] == "superseded"
    assert dup["superseded_by"] == facts["マスターは夕食を軽めにしている"]["id"]
    assert facts["マスターは犬が好き"]["status"] == "active"  # 話題が違えばまとめない


def test_dedup_can_be_turned_off_and_embed_failure_is_harmless(tmp_path: Path):
    store, lt = _setup(tmp_path)
    _remember(
        store,
        lt,
        None,
        [_fact("マスターは夕食を軽めにしている"), _fact("マスターは晩ごはんが少なめ")],
    )
    emb = FakeEmbedder()
    emb.fail = True
    assert _index(store, lt, emb) == (0, 0)  # 失敗しても例外にしない
    emb.fail = False
    assert _index(store, lt, emb, dedup_max_distance=0) == (2, 0)


def test_reset_derived_clears_embeddings(tmp_path: Path):
    store, lt = _setup(tmp_path)
    _remember(store, lt, None, [_fact("マスターは猫を飼っている")])
    _index(store, lt, FakeEmbedder())
    assert lt.reset_derived()["memory_embeddings"] == 1


def test_run_pending_also_embeds(tmp_path: Path):
    store, lt = _setup(tmp_path)
    _remember(store, lt, None, [_fact("マスターは猫を飼っている")])  # 前の版で作った記憶
    sched = MemoryScheduler(
        lt,
        object(),  # type: ignore[arg-type]
        CharacterRegistry(tmp_path / "characters"),
        "base",
        startup_delay_seconds=-1,
        embedder=FakeEmbedder(),
    )
    assert asyncio.run(sched.run_pending())["embedded"] == 1


# --- 思い出す ---


def _recaller(lt: LongTermStore, emb: FakeEmbedder | None = None, **kw: Any) -> Recaller:
    return Recaller(lt, emb, **kw)


def test_recall_combines_fixed_slot_and_search(tmp_path: Path):
    store, lt = _setup(tmp_path)
    _remember(
        store,
        lt,
        "eva",
        [
            # とても大事(重要度 0.8 以上)→ 固定枠
            _fact("マスターの名前は太郎", category="profile", importance=0.9),
            _fact("マスターは夕食を軽めにしている"),
            _fact("マスターは猫を飼っている", kind="inference"),
            _fact("マスターは12月1日に歯医者に行く", category="plan", expires_at="2026-12-01"),
        ],
    )
    emb = FakeEmbedder()
    _index(store, lt, emb)
    r = asyncio.run(
        _recaller(lt, emb).recall("晩ごはん何にしよう", "eva", today=date(2026, 11, 29))
    )
    assert r.block is not None
    assert "マスターの名前は太郎" in r.block  # 話題に関係なく入る
    assert "マスターは夕食を軽めにしている" in r.block  # 言い換えで見つかった
    assert "猫" not in r.block  # 関係ない記憶は入れない
    assert "記録によると" in r.block  # 使い方の決まりも一緒に付く
    assert r.debug["vector"] == "on"
    assert len(r.ids) == 2
    # 推測は、そうと分かるように印を付ける
    r2 = asyncio.run(_recaller(lt, emb).recall("猫の話", "eva", today=date(2026, 11, 29)))
    assert "(推測)マスターは猫を飼っている" in (r2.block or "")
    # 期限を過ぎた予定は入れない
    r3 = asyncio.run(_recaller(lt, emb).recall("歯医者", "eva", today=date(2026, 12, 2)))
    assert "歯医者" not in (r3.block or "")
    r4 = asyncio.run(_recaller(lt, emb).recall("歯医者", "eva", today=date(2026, 11, 30)))
    assert "歯医者" in (r4.block or "")


def test_pinned_fact_is_always_in_fixed_slot(tmp_path: Path):
    store, lt = _setup(tmp_path)
    _remember(store, lt, None, [_fact("マスターは甘いものが苦手", importance=0.1)])
    with lt._tx() as c:
        c.execute("UPDATE facts SET pinned=1")
    r = asyncio.run(_recaller(lt).recall("まったく別の話", None))
    assert r.block is not None and "甘いものが苦手" in r.block


def test_recall_skips_episodes_still_in_short_term(tmp_path: Path):
    store, lt = _setup(tmp_path)
    sid = _remember(store, lt, "eva", [], "マスターは映画を見に行った")
    in_window = {r["id"] for r in store.recent_history_rows(sid, 2500)}
    emb = FakeEmbedder()
    _index(store, lt, emb)
    r = asyncio.run(_recaller(lt, emb).recall("映画", "eva", exclude_message_ids=in_window))
    assert r.block is None  # まだ会話の中に原文があるので、出来事としては入れない
    r = asyncio.run(_recaller(lt, emb).recall("映画", "eva"))
    assert r.block is not None and "映画を見に行った" in r.block


def test_greeting_recalls_recent_episodes_and_generic_mode_has_none(tmp_path: Path):
    store, lt = _setup(tmp_path)
    for i in range(3):
        _remember(store, lt, "eva", [], f"出来事{i}")
    r = asyncio.run(_recaller(lt).recall(None, "eva"))
    assert r.block is not None
    assert "出来事2" in r.block and "出来事1" in r.block and "出来事0" not in r.block
    # 汎用モードは出来事を思い出さない(事実だけ)
    assert asyncio.run(_recaller(lt).recall(None, None, include_episodes=False)).block is None


def test_recall_falls_back_to_keywords_when_embedding_fails(tmp_path: Path):
    store, lt = _setup(tmp_path)
    _remember(store, lt, None, [_fact("マスターはコーヒーが苦手")])
    emb = FakeEmbedder()
    emb.fail = True
    r = asyncio.run(_recaller(lt, emb).recall("コーヒーを淹れようか", None))
    assert r.block is not None and "コーヒーが苦手" in r.block
    assert r.debug["vector"].startswith("error")


def test_recall_respects_token_budget(tmp_path: Path):
    store, lt = _setup(tmp_path)
    _remember(store, lt, None, [_fact(f"マスターは映画{'が好き' * 20}{i}") for i in range(5)])
    r = asyncio.run(_recaller(lt, recall_tokens=100).recall("映画", None))
    assert r.block is not None and len(r.ids) == 1  # 1件 約70トークン。2件目は入らない


def test_relative_day():
    today = date(2026, 11, 29)
    # 時刻は UTC。日本時間でも同じ日になる昼ごろの時刻で確かめる
    assert relative_day("2026-11-29T03:00:00Z", today) == "今日"
    assert relative_day("2026-11-28T03:00:00Z", today) == "昨日"
    assert relative_day("2026-11-26T03:00:00Z", today) == "3日前(11月26日)"
    assert relative_day("壊れた値", today) == "以前"


def test_ollama_base_strips_v1():
    assert ollama_base("http://127.0.0.1:11434/v1") == "http://127.0.0.1:11434"
    assert ollama_base("http://127.0.0.1:11434/v1/") == "http://127.0.0.1:11434"
    assert ollama_base("http://host:1") == "http://host:1"


# --- 会話への組み込み ---


class RecordingLLM:
    def __init__(self) -> None:
        self.calls: list[list[dict[str, str]]] = []

    async def stream_chat(self, messages, *, model=None) -> AsyncIterator[str]:
        self.calls.append(messages)
        yield "かしこまりました。"

    async def is_reachable(self) -> bool:
        return True


def _pack(settings: Settings, char_id: str, llm_block: str = "") -> None:
    root = settings.characters_dir / char_id
    (root / "persona").mkdir(parents=True)
    (root / "character.yaml").write_text(
        f"schema_version: 1\nid: {char_id}\ndisplay_name: {char_id}\n{llm_block}",
        encoding="utf-8",
    )


def _chat(c: TestClient, content: str) -> None:
    with c.websocket_connect(f"/v1/stream?token={TOKEN}") as ws:
        c.post("/v1/chat", headers=H, json={"content": content})
        while ws.receive_json()["type"] not in ("message_done", "notice"):
            pass


def _app_with_memory(tmp_path: Path, llm: RecordingLLM, cfg: str = "", llm_block: str = "") -> Any:
    if cfg:
        (tmp_path / "config.yaml").write_text(cfg, encoding="utf-8")
    settings = Settings.load(data_dir=tmp_path)
    _pack(settings, "eva", llm_block)
    store = Store(settings.db_path)
    lt = LongTermStore(store.path)
    store.set_state("character.active", "eva")
    _remember(store, lt, None, [_fact("マスターは夕食を軽めにしている")])
    emb = FakeEmbedder()
    _index(store, lt, emb)
    return create_app(settings=settings, token=TOKEN, dev=True, llm=llm, embedder=emb), store


def test_chat_puts_recalled_memory_after_persona(tmp_path: Path):
    llm = RecordingLLM()
    app, store = _app_with_memory(tmp_path, llm)
    with TestClient(app) as c:
        _chat(c, "晩ごはん何にしよう")
        _chat(c, "今日はいい天気")
        sid = c.get("/v1/memory/recall", headers=H, params={"q": "晩ごはん"}).json()
        assert "夕食を軽め" in sid["block"]
    first, second = llm.calls[:2]  # 3つ目は終了時の記憶づくり
    assert first[0]["role"] == "system" and "マスターは夕食を軽めにしている" in first[0]["content"]
    assert "夕食" not in second[0]["content"]  # 関係ない話題では入れない
    logs = store.turn_logs(store.resumable_session("eva", 6) or "")
    assert len(json.loads(logs[0]["recalled_ids"])) == 1
    assert json.loads(logs[1]["recalled_ids"]) == []
    # 人格の指紋は記憶の有無で変わらない(人格を変えたときだけ変わる)
    assert logs[0]["persona_hash"] == logs[1]["persona_hash"]


def test_chat_without_recall_when_disabled(tmp_path: Path):
    llm = RecordingLLM()
    app, _ = _app_with_memory(tmp_path, llm, cfg="memory:\n  recall_enabled: false\n")
    with TestClient(app) as c:
        _chat(c, "晩ごはん何にしよう")
    assert "夕食" not in llm.calls[0][0]["content"]


def test_model_mode_does_not_send_memory(tmp_path: Path):
    # model モードは system を送らない(送ると Modelfile の人格が消える)ので、記憶も足さない
    llm = RecordingLLM()
    block = "llm:\n  model: eva\n  system_prompt: model\n"
    app, _ = _app_with_memory(tmp_path, llm, llm_block=block)
    with TestClient(app) as c:
        _chat(c, "晩ごはん何にしよう")
    assert all(m["role"] != "system" for m in llm.calls[0])


# --- 測定をもとにした調整(記憶まわりの調整 段2) ---


def test_topic_terms_drop_words_found_in_any_talk():
    assert topic_terms("今日は疲れたよ") == (["は疲れ", "疲れた"], [])
    assert topic_terms("ただいま") == ([], [])
    trigrams, short = topic_terms("明日の天気どうかな")
    assert "天気" in short and "明日" not in short
    assert "うかな" not in trigrams and "の天気" in trigrams
    assert "コーヒ" in topic_terms("コーヒーでも飲もうかな")[0]  # 話題の言葉は残る


def test_topic_only_keyword_search_ignores_common_words(tmp_path: Path):
    store, lt = _setup(tmp_path)
    _remember(store, lt, "eva", [_fact("今日は会議があった"), _fact("天気の話が好き")])
    texts = [h.text for h in lt.search_keyword("今日は寒いね", "eva")]
    assert texts == ["今日は会議があった"]  # 言葉だけの一致で、関係のない記憶が当たる
    assert lt.search_keyword("今日は寒いね", "eva", topic_only=True) == []
    hits = lt.search_keyword("明日の天気どうかな", "eva", topic_only=True)
    assert [h.text for h in hits] == ["天気の話が好き"]


def test_max_episodes_is_a_setting(tmp_path: Path):
    store, lt = _setup(tmp_path)
    for i in range(6):
        _remember(store, lt, "eva", [], f"映画の話を{i}回した")
    for limit in (3, 5):
        r = asyncio.run(Recaller(lt, None, max_episodes=limit).recall("映画の話", "eva"))
        assert len(r.debug["episodes"]) == limit
