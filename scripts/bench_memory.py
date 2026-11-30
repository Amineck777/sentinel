"""記憶の重さの計測(設計の健康診断 2026-11-30 の H1)。

記憶を数千件まで作り、思い出し・記憶の整理・話題づくり・グラフの画面が
「どれだけ時間がかかるか」と「そのあいだ会話の流れ(イベントループ)がどれだけ止まるか」を測る。

コアの処理はすべて1本のイベントループの上で動く。重い計算や SQLite を同期のまま呼ぶと、
そのあいだ返事の文字・声・WebSocket が止まる。ここではそれを数字にする。

使い方(リポジトリ直下で。Windows は1行ずつ):
    core\\.venv\\Scripts\\python.exe scripts\\bench_memory.py
    core\\.venv\\Scripts\\python.exe scripts\\bench_memory.py --facts 1000 5000 20000

- 一時フォルダに DB を作って測る。あなたの記憶(sentinel.db)には触らない
- LLM と埋め込みは偽物(決まった答え・決まったベクトル)。LLM の待ち時間は含まない
  (GPU の時間ではなく、CPU と SQLite の時間だけを測るため)
- 埋め込みは 768 次元(embeddinggemma と同じ)。話題ごとにまとまるように作る
- 結果は Markdown の表で出す。手入れ帳や健康診断のレポートに貼れる
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import random
import statistics
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any, TypeVar

# リポジトリの core/ を読み込めるようにする(core\.venv から動かす前提だが、念のため)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from sentinel_core.character.registry import CharacterRegistry  # noqa: E402
from sentinel_core.memory import topics  # noqa: E402
from sentinel_core.memory.graph import MemoryGraph, connect  # noqa: E402
from sentinel_core.memory.longterm import (  # noqa: E402
    Extraction,
    LongTermStore,
    NewEntity,
    NewEpisode,
    NewFact,
)
from sentinel_core.memory.organizer import Organizer  # noqa: E402
from sentinel_core.memory.recall import Recaller  # noqa: E402
from sentinel_core.memory.scheduler import MemoryScheduler  # noqa: E402
from sentinel_core.memory.store import Store  # noqa: E402

T = TypeVar("T")

DIM = 768  # embeddinggemma の次元
TOPIC_COUNT = 40  # 話題の数(同じ話題の記憶は意味が近くなる)
FACTS_PER_SESSION = 20  # 1回の記憶づくりで作る事実の数(実際は数件だが、作る時間を短くするため多め)
ENTITY_POOL = 300  # 人・もの の種類

# それらしい文を作るための言葉(中身に意味は無い。キーワード検索が働く程度に散らす)
SUBJECTS = ["仕事", "猫", "コーヒー", "Python", "旅行", "映画", "料理", "読書", "ゲーム", "音楽"]
VERBS = ["が好き", "を始めた", "で悩んでいる", "に詳しい", "を続けている", "をやめた"]


class FakeEmbedder:
    """決まったベクトルを返す埋め込み。文の先頭の [話題番号] で、話題ごとにまとまる向きにする。"""

    model = "bench-embed"

    def __init__(self) -> None:
        rng = random.Random(0)
        # 話題ごとの中心の向き
        self._centers = [[rng.gauss(0, 1) for _ in range(DIM)] for _ in range(TOPIC_COUNT)]

    def vector(self, text: str) -> list[float]:
        seed = int(hashlib.sha1(text.encode("utf-8")).hexdigest()[:8], 16)
        rng = random.Random(seed)
        topic = seed % TOPIC_COUNT
        if text.startswith("[") and "]" in text:
            topic = int(text[1 : text.index("]")]) % TOPIC_COUNT
        # 中心 + ゆらぎ。ゆらぎの大きさで、同じ話題の記憶どうしの距離(0.1〜0.4 くらい)が決まる
        v = [c + rng.gauss(0, 0.6) for c in self._centers[topic]]
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    async def embed(
        self, texts: Sequence[str], *, query: bool = False, timeout: float | None = None
    ) -> list[list[float]]:
        return [self.vector(t) for t in texts]


class QuietLLM:
    """整理係の質問に「何もなし」と答える LLM(LLM の待ち時間は測らない)。"""

    async def complete_json(self, messages: list[dict[str, str]], model: str | None = None) -> str:
        return json.dumps({"results": []})

    async def stream_chat(
        self, messages: Any, *, model: str | None = None
    ) -> Any:  # pragma: no cover
        raise NotImplementedError

    async def is_reachable(self) -> bool:  # pragma: no cover
        return True


# ---------------------------------------------------------------- 記憶を作る


def fill(store: Store, lt: LongTermStore, n_facts: int, rng: random.Random) -> None:
    """事実を n_facts 件、出来事と人・ものも一緒に作る(実際の記憶づくりと同じ書き込みの道)。"""
    made = 0
    session_no = 0
    while made < n_facts:
        session_no += 1
        sid = store.ensure_session(None, "eva")
        store.add_message(sid, "user", f"話した {session_no}", character_id="eva")
        store.add_message(sid, "assistant", "はい", character_id="eva")
        pending = lt.pending_messages(sid)
        ids = [m.id for m in pending]
        facts = []
        for _ in range(min(FACTS_PER_SESSION, n_facts - made)):
            topic = rng.randrange(TOPIC_COUNT)
            text = (
                f"[{topic}] マスターは{rng.choice(SUBJECTS)}{rng.choice(VERBS)}"
                f"({made}:{rng.randrange(10**6)})"
            )
            facts.append(NewFact("preference", text, "fact", 0.8, rng.random(), None, ids))
            made += 1
        entities = [NewEntity(f"人物{rng.randrange(ENTITY_POOL)}", "person") for _ in range(3)]
        lt.save_extraction(
            session_id=sid,
            character_id="eva",
            messages=pending,
            result=Extraction(
                episode=NewEpisode(f"[{session_no % TOPIC_COUNT}] 会話 {session_no}", 0.5, ids),
                facts=facts,
                entities=entities,
            ),
            model="eva",
            started_at="2026-11-29T01:00:00Z",
            duration_ms=1,
        )


# ---------------------------------------------------------------- 測る道具


async def with_lag(job: Callable[[], Awaitable[T]]) -> tuple[T, float, float]:
    """job を動かしながら、イベントループの遅れを測る。(結果, かかった秒, いちばん長い停止の秒)

    5 ミリ秒ごとに起きる小さなタスクを横で走らせ、予定より何秒遅れて起きたかの最大を取る。
    これが「そのあいだ返事の文字や声が止まる長さ」にあたる。
    """
    stop = asyncio.Event()
    worst = 0.0

    async def ticker() -> None:
        nonlocal worst
        while not stop.is_set():
            t = time.perf_counter()
            await asyncio.sleep(0.005)
            worst = max(worst, time.perf_counter() - t - 0.005)

    tick = asyncio.create_task(ticker())
    await asyncio.sleep(0.01)  # ticker が動き始めるのを待つ
    t0 = time.perf_counter()
    result = await job()
    took = time.perf_counter() - t0
    stop.set()
    await tick
    return result, took, worst


async def sync_job(fn: Callable[[], T]) -> T:
    """同期の関数を、今のコアと同じく「イベントループの上でそのまま」呼ぶ。"""
    return fn()


def ms(sec: float) -> str:
    return f"{sec * 1000:,.0f} ms"


# ---------------------------------------------------------------- 本体


async def bench(n_facts: int) -> dict[str, Any]:
    """事実 n_facts 件の DB を作って、各処理の時間と停止を測る。"""
    rng = random.Random(n_facts)
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "bench.db")
        lt = LongTermStore(store.path)
        embedder = FakeEmbedder()
        out: dict[str, Any] = {"facts": n_facts}

        t0 = time.perf_counter()
        fill(store, lt, n_facts, rng)
        out["fill_sec"] = time.perf_counter() - t0

        # 埋め込みを作って「意味が近い」線を張る(記憶づくりの後半と同じ処理)
        sched = MemoryScheduler(
            lt,
            QuietLLM(),  # type: ignore[arg-type]
            CharacterRegistry(Path(tmp) / "characters"),
            "eva",
            startup_delay_seconds=-1,
            embedder=embedder,
            infer_nodes_per_run=0,
        )
        _, took, lag = await with_lag(sched.index_embeddings)
        out["index"] = (took, lag)

        # 思い出し(毎ターン、返事の前に動く)
        recaller = Recaller(lt, embedder)
        recalls = []
        worst_lag = 0.0
        for q in [
            "コーヒーが好きだったよね",
            "最近の仕事どう?",
            "猫の話をして",
            "旅行の予定",
            "映画",
        ]:
            _, took, lag = await with_lag(lambda q=q: recaller.recall(q, "eva"))
            recalls.append(took)
            worst_lag = max(worst_lag, lag)
        out["recall"] = (statistics.median(recalls), worst_lag)

        # 記憶の窓のグラフ(画面を開くたび)
        graph = MemoryGraph(store.path)
        _, took, lag = await with_lag(lambda: sync_job(lambda: graph.graph(limit=2000)))
        out["graph_view"] = (took, lag)

        # 整理係の候補探し(意味の近い事実の組。全部の組の距離を測る)
        _, took, lag = await with_lag(
            lambda: sync_job(
                lambda: lt.close_pairs(embedder.model, ["fact"], max_distance=0.3, limit=500)
            )
        )
        out["close_pairs"] = (took, lag)

        # 話題のまとまり(Louvain 法)
        def groups() -> int:
            with connect(store.path) as c:
                return len(topics.find_groups(c, 4, 12))

        _, took, lag = await with_lag(lambda: sync_job(groups))
        out["topics"] = (took, lag)

        # 整理を1回まるごと(LLM は「何もなし」と即答)
        organizer = Organizer(
            store.path,
            lt,
            QuietLLM(),  # type: ignore[arg-type]
            lock=sched.lock,
            embed_model=lambda: embedder.model,
            default_model="eva",
        )
        result, took, lag = await with_lag(lambda: organizer.run("manual"))
        out["organize"] = (took, lag)
        out["organize_status"] = result.get("status")
        # sqlite-vec を読み込めたか
        # (読み込めないと、候補探しと意味の検索は Python で全部測るので遅い)
        out["sqlite_vec"] = bool(lt._vec_ok)
        return out


def table(rows: list[dict[str, Any]]) -> str:
    """結果を Markdown の表にする。各欄は「かかった時間 / いちばん長い停止」。"""
    head = ["処理(かかった時間 / 会話の流れが止まった最長)"] + [
        f"事実 {r['facts']:,} 件" for r in rows
    ]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    names = [
        ("index", "埋め込みと「意味が近い」線(記憶づくりの後半)"),
        ("recall", "思い出し(毎ターン。5回の中央値 / 最長)"),
        ("graph_view", "記憶の窓のグラフ(2,000 点。ループの上で直接)"),
        ("close_pairs", "(中身の重さ)整理係の候補探し。ループの上で直接呼んだ場合"),
        ("topics", "(中身の重さ)話題のまとまり。ループの上で直接呼んだ場合"),
        ("organize", "整理を1回まるごと(実際の動き。LLM の時間を除く)"),
    ]
    for key, label in names:
        cells = [f"{ms(r[key][0])} / {ms(r[key][1])}" for r in rows]
        lines.append("| " + " | ".join([label, *cells]) + " |")
    lines.append(
        "| (参考)sqlite-vec | "
        + " | ".join("あり" if r["sqlite_vec"] else "なし" for r in rows)
        + " |"
    )
    return "\n".join(lines)


async def main_async(sizes: list[int]) -> None:
    rows = []
    for n in sizes:
        print(f"事実 {n:,} 件で測っています…", file=sys.stderr, flush=True)
        rows.append(await bench(n))
    print(table(rows))


def main() -> int:
    ap = argparse.ArgumentParser(description="記憶の重さの計測(健康診断 H1)")
    ap.add_argument(
        "--facts", type=int, nargs="+", default=[1000, 5000], help="作る事実の数(複数可)"
    )
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows の画面でも日本語を出す
    asyncio.run(main_async(args.facts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
