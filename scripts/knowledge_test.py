"""手元の資料(知識)の入り方を測る: 関係ない話に混ざらないか、聞いたときに見つかるか。

使い方(リポジトリ直下で。歯車でフォルダを選び、読み込みが終わってから。Ollama を起動しておく):
    core\\.venv\\Scripts\\python.exe scripts\\knowledge_test.py

距離の上限(config.yaml の knowledge.max_distance)を変えながら、2つを数える。
- 混ざりもの: 日常の一言(「晩ごはん何にしよう」など。recall_test.py と同じ20件)で資料が入った数。
  少ないほどよい
- 見つかった: 資料の題名と見出しから作った問い(「〇〇の△△ってどうだったっけ」)で、
  そのファイルが入った割合。題名の言葉をそのまま使う易しい問いなので、低ければ厳しすぎる

LLM は使わない。DB は読むだけ。画面に出すのは数字だけで、資料の文も名前も出さない。
"""

from __future__ import annotations

import argparse
import asyncio
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT.parent / "core")]

from recall_test import DAILY, EMBED_TIMEOUT  # noqa: E402

from sentinel_core.db import Store  # noqa: E402
from sentinel_core.knowledge import KnowledgeConfig, KnowledgeService  # noqa: E402
from sentinel_core.memory.embedder import Embedder, OllamaEmbedder, ollama_base  # noqa: E402
from sentinel_core.settings import Settings  # noqa: E402

DISTANCES = (0.35, 0.4, 0.45, 0.5, 0.55)


def make_questions(service: KnowledgeService, n: int, seed: int = 0) -> list[tuple[str, str]]:
    """(問い, ファイルの ID)。ファイルが偏らないよう、1ファイル1問にする。"""
    docs = [d for d in service.store.list_docs() if d["chunks"]]
    picked = random.Random(seed).sample(docs, min(n, len(docs)))
    out: list[tuple[str, str]] = []
    for d in picked:
        doc = service.store.doc(d["id"])
        headings = [c["heading"] for c in doc["chunks"] if c["heading"]] if doc else []
        topic = f"{d['title']}の{headings[0].split(' › ')[-1]}" if headings else d["title"]
        out.append((f"{topic}ってどうだったっけ", d["id"]))
    return out


async def measure(
    store: Store, embedder: Embedder, cfg: dict[str, float], n: int
) -> list[tuple[float, int, int, int]]:
    """距離ごとの (上限, 混ざりものの数, 見つかった数, 問いの数)。"""
    rows: list[tuple[float, int, int, int]] = []
    for limit in DISTANCES:
        service = KnowledgeService(
            store, embedder, KnowledgeConfig.from_dict({**cfg, "max_distance": limit})
        )
        noise = sum([bool((await service.look(text)).hits) for text in DAILY])
        questions = make_questions(service, n)
        found = sum(
            [
                any(h.doc_id == doc_id for h in (await service.look(q)).hits)
                for q, doc_id in questions
            ]
        )
        rows.append((limit, noise, found, len(questions)))
    return rows


async def run(settings: Settings, n: int) -> int:
    store = Store(settings.db_path)
    mem = settings.data["memory"]
    embedder = OllamaEmbedder(
        mem.get("embed_endpoint") or ollama_base(settings.llm_endpoint),
        str(mem["embed_model"]),
        timeout_sec=EMBED_TIMEOUT,
    )
    cfg = settings.data["knowledge"]
    service = KnowledgeService(store, None, KnowledgeConfig.from_dict(cfg))
    counts = service.store.counts()
    if not counts["embedded"]:
        print("読み込んだ資料がありません。歯車でフォルダを選び、読み込みが終わってから測ります")
        return 1
    if service.settings.mode() != "always":
        print("歯車の「手元の資料の使い方」を「いつも」にしてから測ります")
        return 1
    try:
        rows = await measure(store, embedder, cfg, n)
    finally:
        await embedder.aclose()
    print(f"資料 {counts['docs']} ファイル・{counts['chunks']} 個、モデル {embedder.model}\n")
    print("| 距離の上限 | 混ざりもの | 見つかった |")
    print("|---|---|---|")
    for limit, noise, found, total in rows:
        now = "(今)" if limit == cfg["max_distance"] else ""
        print(f"| {limit}{now} | {noise}/{len(DAILY)} | {found}/{total} |")
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows の画面でも日本語を出す
    ap = argparse.ArgumentParser(description="手元の資料の入り方を測る")
    ap.add_argument("--data-dir", type=Path, help="アプリのデータの場所(ふだんは不要)")
    ap.add_argument("--n", type=int, default=30, help="問いの数")
    args = ap.parse_args()
    return asyncio.run(run(Settings.load(args.data_dir), args.n))


if __name__ == "__main__":
    raise SystemExit(main())
