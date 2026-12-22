"""思い出しテスト: 探したい記憶が、返事の前に入る枠に入るかを採点する(設計書 v0.1 の段1)。

返事は作らず、思い出すところだけを動かす。同じ問いで何度でも回せるので、調整値や
埋め込みモデルを変えた前後を数字で比べられる。

使い方(リポジトリ直下で。Windows は1行ずつ。Ollama を起動しておく):
1) 問いを作る(最初に1回だけ。数分)
    core\\.venv\\Scripts\\python.exe scripts\\recall_test.py make
   - 実際の記憶から30件を選び、土台のモデルに「マスターが聞きそうな問い」を書かせる
   - 問いは {APP_DATA}\\recall_test\\cases.yaml に残る。おかしい問いは、消すか直してよい
2) 今の設定で採点する。--set を付けると、今の設定と並べて比べる
    core\\.venv\\Scripts\\python.exe scripts\\recall_test.py run
    core\\.venv\\Scripts\\python.exe scripts\\recall_test.py run --set memory.recall_tokens=500
   - --set を2つ以上付けて --each も付けると、1つずつ変えた結果と、全部変えた結果を並べる
3) 埋め込みモデルを比べる(先に ollama pull しておく。モデルごとに距離の上限も振って比べる)
    core\\.venv\\Scripts\\python.exe scripts\\recall_test.py models qwen3-embedding:0.6b bge-m3

見る数字:
- 入った: 探したい記憶が枠に入った問いの割合(高いほどよい)
- 順位: 検索で入ったときに、点の高い方から何番目か(小さいほどよい)
- 混ざりもの: 日常の一言(「晩ごはん何にしよう」など)で入った、関係の薄い記憶の数(少ないほどよい)。
  関係が薄いかは土台のモデルが1組につき1回だけ決め、judged.yaml に残す(直してよい)。
  固定枠(毎回入れる大事な事実)は話題に関係なく入るものなので、数えない

記憶は書き換えない。DB を一時フォルダへ写し、写しの方で試す。画面に出すのは数字だけで、
記憶の文が入るもの(問い・判定・結果の詳細)は {APP_DATA}\\recall_test\\ にだけ残す(git の外)。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import sqlite3
import statistics
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml

# リポジトリの core/ を読み込めるようにする(core\.venv から動かす前提だが、念のため)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from sentinel_core.db import Store, copy_db  # noqa: E402
from sentinel_core.evals.core_mode import parse_set  # noqa: E402
from sentinel_core.llm.client import LLMUnavailableError  # noqa: E402
from sentinel_core.llm.json_reply import json_object  # noqa: E402
from sentinel_core.llm.openai_compat import OpenAICompatClient  # noqa: E402
from sentinel_core.memory.embedder import (  # noqa: E402
    Embedder,
    EmbedError,
    OllamaEmbedder,
    ollama_base,
)
from sentinel_core.memory.graph import ENTITY_KINDS  # noqa: E402
from sentinel_core.memory.longterm import LongTermStore  # noqa: E402
from sentinel_core.memory.recall import Recaller, wants_fixed  # noqa: E402
from sentinel_core.settings import Settings  # noqa: E402

# LLM に1回聞く関数(テストでは偽物に差し替える)
Ask = Callable[[str, str], Awaitable[str]]

# 選ぶ記憶の割合。足りない種類の分は、ほかの種類で埋める
SHARE = {"fact": 0.5, "episode": 0.3, "entity": 0.2}
TYPE_NAME = {"fact": "事実", "episode": "出来事", "entity": "人・もの"}
# 問いと記憶で同じ文字がこれだけ続いたら、言い換えになっていないとみて1回だけ書き直させる
MAX_SAME_CHARS = 4
# models で試す、意味の検索の距離の上限。同じ「近さ」でも距離の値はモデルごとに違うので、
# 1つの値だけで比べると不公平になる
DISTANCES = (0.35, 0.45, 0.55, 0.65)
EMBED_BATCH = 32
EMBED_TIMEOUT = 300.0  # 測るときは待つ(会話中の3秒で打ち切ると、遅いだけで外れた扱いになる)

# 思い出しに効く設定。これ以外を --set しても結果は変わらないので、書き間違いとして断る
RECALL_KEYS = frozenset(
    {
        "embed_model",
        "fixed_tokens",
        "recall_tokens",
        "recall_max_distance",
        "recall_follow_relations",
        "recall_related_max",
        "recall_related_min_score",
        "recall_inferred_weight",
        "recall_archived_weight",
        "recall_max_episodes",
        "recall_keyword_topic_only",
    }
)

DAILY = (
    "晩ごはん何にしよう",
    "今日は寒いね",
    "ちょっと休憩する",
    "おもしろい話して",
    "眠くなってきた",
    "明日の天気どうかな",
    "ただいま",
    "コーヒーでも飲もうかな",
    "この曲いいね",
    "なんか暇だなあ",
    "今日は疲れたよ",
    "そろそろお風呂に入るね",
    "ありがとう、助かった",
    "今何時だっけ",
    "週末どうしようかな",
    "部屋を片付けないと",
    "計算を手伝って",
    "さっきの話の続きなんだけど",
    "洗濯物が乾かない",
    "ちょっと買い物に行ってくる",
)

QUESTION_SYSTEM = """あなたはテストの問題を作る係です。キャラクターは演じません。
渡された記憶を、本人(マスター)がアシスタントに思い出してほしいときに言いそうな一言を1つ書き、
JSON だけで答えてください。

- 記憶に書かれている言葉をそのまま使わず、別の言い方にする(記憶に「夕食」とあれば「晩ごはん」)。
  人や物の名前も、できれば説明に言い換える
- その記憶でないと答えられない一言にする。答えは一言の中に書かない
- 話し言葉で、30文字くらいまで

出力の形: {"question": "..."}
"""

JUDGE_SYSTEM = """あなたはテストの採点係です。キャラクターは演じません。
マスターの一言に返事をするとき、番号つきの記憶のうち、触れると自然なものの番号だけを選び、
JSON だけで答えてください。

- 話題がはっきり重なるものだけを選ぶ。こじつけないと結び付かないものは選ばない
- どれも関係が薄ければ空にする

出力の形: {"related": [1, 3]}
"""


# ---------------------------------------------------------------- 問いを作る


def same_chars(a: str, b: str) -> int:
    """2つの文で、同じ文字が続くいちばん長い所の長さ。"""
    best = 0
    row = [0] * (len(b) + 1)
    for ca in a:
        new = [0] * (len(b) + 1)
        for j, cb in enumerate(b, start=1):
            if ca == cb:
                new[j] = row[j - 1] + 1
                best = max(best, new[j])
        row = new
    return best


def pick_targets(db: Path, n: int, today: date, seed: int = 0) -> list[dict[str, Any]]:
    """探してほしい記憶を選ぶ。accept は「入っていれば正解」とみなす記憶の ID。

    固定枠に入る事実は選ばない(話題に関係なく毎回入るので、検索の良し悪しが分からない)。
    人・ものは名前だけなので、それに触れている記憶のどれかが入れば正解にする。
    """
    pools: dict[str, list[dict[str, Any]]] = {"fact": [], "episode": [], "entity": []}
    kinds = ",".join(f"'{k}'" for k in ENTITY_KINDS)
    with closing(sqlite3.connect(db)) as c:
        c.row_factory = sqlite3.Row
        for r in c.execute(
            "SELECT * FROM facts WHERE status='active' AND archived_at IS NULL "
            "AND subject='master' ORDER BY rowid"
        ):
            f = dict(r)
            # 期限のある予定は、日がたつと思い出さなくなる決まりなので、問いに向かない
            if wants_fixed(f, today) or f["expires_at"]:
                continue
            pools["fact"].append(_target("fact", f["id"], f["content"], f["source_character_id"]))
        for r in c.execute(
            "SELECT * FROM episodes WHERE status='active' AND archived_at IS NULL "
            "AND kind='normal' AND character_id IS NOT NULL ORDER BY rowid"
        ):
            pools["episode"].append(_target("episode", r["id"], r["summary"], r["character_id"]))
        for r in c.execute(
            f"SELECT id, label FROM mem_nodes WHERE kind IN ({kinds}) AND status='active' "
            "ORDER BY rowid"
        ).fetchall():
            about = c.execute(
                "SELECT n.id, n.label, n.character_id, n.kind FROM mem_edges e "
                "JOIN mem_nodes n ON n.id = CASE WHEN e.src=:id THEN e.dst ELSE e.src END "
                "WHERE (e.src=:id OR e.dst=:id) AND e.type='mentions' AND e.status='active' "
                "AND n.status='active' AND n.kind IN ('fact','episode') ORDER BY n.rowid",
                {"id": r["id"]},
            ).fetchall()
            if not about:
                continue
            # 名前だけでは問いを作れないので、それに触れている記憶を2件まで添える
            text = f"{r['label']}(" + " / ".join(a["label"] for a in about[:2]) + ")"
            target = _target("entity", r["id"], text, about[0]["character_id"])
            target["accept"] += [a["id"] for a in about]
            pools["entity"].append(target)

    rng = random.Random(seed)
    for pool in pools.values():
        rng.shuffle(pool)
    chosen: list[dict[str, Any]] = []
    for kind, share in SHARE.items():
        take = round(n * share)
        chosen += pools[kind][:take]
        pools[kind] = pools[kind][take:]
    rest = [t for pool in pools.values() for t in pool]
    return chosen + rest[: n - len(chosen)]


def _target(kind: str, item_id: str, text: str, character_id: str | None) -> dict[str, Any]:
    return {
        "type": kind,
        "memory": text,
        "question": "",
        "character_id": character_id,
        "accept": [item_id],
    }


async def write_questions(
    targets: list[dict[str, Any]], ask: Ask, progress: Callable[[int], None]
) -> list[dict[str, Any]]:
    """記憶ごとに問いを書かせる。答えが読めなかった記憶は飛ばす。"""
    out = []
    for i, t in enumerate(targets, start=1):
        question = await _question(t["memory"], ask)
        if question and same_chars(question, t["memory"]) >= MAX_SAME_CHARS:
            # 同じ言葉が残っていたら、1回だけ書き直させる(それでも残れば、そのまま使う)
            again = await _question(
                f"{t['memory']}\n\n前に書いた「{question}」は、記憶と同じ言葉が残っています。"
                "別の言い方にしてください。",
                ask,
            )
            if again and same_chars(again, t["memory"]) < same_chars(question, t["memory"]):
                question = again
        if question:
            out.append({**t, "question": question})
        progress(i)
    return out


async def _question(memory: str, ask: Ask) -> str:
    try:
        data = json_object(await ask(QUESTION_SYSTEM, f"記憶: {memory}"), ValueError)
    except ValueError:
        return ""
    return str(data.get("question") or "").strip() if isinstance(data, dict) else ""


# ---------------------------------------------------------------- 採点する


class CachedEmbedder:
    """問いの埋め込みを覚えておく。設定を変えて何度も回しても、埋め込みは1回で済む。"""

    def __init__(self, inner: Embedder) -> None:
        self._inner = inner
        self._cache: dict[str, list[float]] = {}
        self.query_ms: list[float] = []  # 1つの問いの埋め込みにかかった時間

    @property
    def model(self) -> str:
        return self._inner.model

    async def embed(
        self, texts: Sequence[str], *, query: bool = False, timeout: float | None = None
    ) -> list[list[float]]:
        if not query:
            return await self._inner.embed(texts, query=False, timeout=timeout)
        for t in texts:
            if t not in self._cache:
                start = time.perf_counter()
                [self._cache[t]] = await self._inner.embed([t], query=True, timeout=timeout)
                self.query_ms.append((time.perf_counter() - start) * 1000)
        return [self._cache[t] for t in texts]


@dataclass
class Score:
    """1つの設定で回した結果。"""

    label: str
    hits: list[bool] = field(default_factory=list)  # 問いごとに、入ったか
    ranks: list[int] = field(default_factory=list)  # 検索で入ったものの順位
    recalled: list[list[str]] = field(default_factory=list)  # 問いごとに、入った記憶の ID
    daily: list[list[str]] = field(default_factory=list)  # 一言ごとに、検索で入った記憶の ID


async def score(
    label: str, recaller: Recaller, questions: list[dict[str, Any]], character: str | None
) -> Score:
    """全部の問いと日常の一言を1回ずつ思い出させる。"""
    out = Score(label)
    for q in questions:
        char = q.get("character_id") or character
        got = await recaller.recall(q["question"], char, include_episodes=char is not None)
        accept = set(q["accept"])
        out.recalled.append(got.ids)
        out.hits.append(bool(accept & set(got.ids)))
        # 枠の中の並びは種類ごとなので、順位は検索の点の高い順で数える(固定枠は点が無い)
        found = sorted(
            (t for t in got.trace if t["slot"] != "fixed"), key=lambda t: t["score"], reverse=True
        )
        rank = next((i for i, t in enumerate(found, start=1) if t["item_id"] in accept), None)
        if rank is not None:
            out.ranks.append(rank)
    for text in DAILY:
        got = await recaller.recall(text, character, include_episodes=character is not None)
        out.daily.append([t["item_id"] for t in got.trace if t["slot"] != "fixed"])
    return out


async def judge_daily(
    scores: Sequence[Score], judged: dict[tuple[str, str], bool], texts: dict[str, str], ask: Ask
) -> int:
    """日常の一言と、入った記憶の組が関係あるかを決める。まだ決めていない組だけ聞く。

    決めた数を返す。judged に足していく。答えが読めない組は決めないまま残す。
    """
    added = 0
    for i, phrase in enumerate(DAILY):
        ids = list(
            dict.fromkeys(x for s in scores for x in s.daily[i] if (phrase, x) not in judged)
        )
        if not ids:
            continue
        lines = "\n".join(f"{n}. {texts.get(x, '')}" for n, x in enumerate(ids, start=1))
        try:
            data = json_object(await ask(JUDGE_SYSTEM, f"一言: {phrase}\n\n{lines}"), ValueError)
        except ValueError:
            continue
        related = data.get("related") if isinstance(data, dict) else None
        if not isinstance(related, list):
            continue
        for n, x in enumerate(ids, start=1):
            judged[(phrase, x)] = n in related
            added += 1
    return added


def noise(s: Score, judged: dict[tuple[str, str], bool]) -> tuple[int, int, int]:
    """(関係の薄い記憶の数, 入った記憶の数, まだ決めていない組の数)。"""
    pairs = [(p, x) for p, ids in zip(DAILY, s.daily, strict=True) for x in ids]
    return (
        sum(judged.get(k) is False for k in pairs),
        len(pairs),
        sum(k not in judged for k in pairs),
    )


def score_table(
    scores: list[Score], questions: list[dict[str, Any]], judged: dict[tuple[str, str], bool]
) -> str:
    """設定ごとの表。1行目(今の設定)から、新しく入った問い(+)と外れた問い(-)も出す。"""
    kinds = [k for k in TYPE_NAME if any(q["type"] == k for q in questions)]
    lines = [
        f"問い {len(questions)} 件、日常の一言 {len(DAILY)} 件",
        "",
        "| 設定 | 入った | "
        + " | ".join(TYPE_NAME[k] for k in kinds)
        + " | 順位 | 混ざりもの | 1行目との差 |",
        "|---|---:|" + "---:|" * len(kinds) + "---:|---:|---|",
    ]
    base = scores[0]
    for s in scores:
        cells = [f"{_rate(s.hits)}"]
        cells += [
            _rate([h for h, q in zip(s.hits, questions, strict=True) if q["type"] == k])
            for k in kinds
        ]
        cells.append(f"{statistics.mean(s.ranks):.1f}" if s.ranks else "-")
        bad, total, unknown = noise(s, judged)
        cells.append(f"{bad} / {total}" + (f"(未判定 {unknown})" if unknown else ""))
        gained = sum(b and not a for a, b in zip(base.hits, s.hits, strict=True))
        lost = sum(a and not b for a, b in zip(base.hits, s.hits, strict=True))
        cells.append("(基準)" if s is base else f"+{gained} / -{lost}")
        lines.append(f"| {s.label} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _rate(hits: list[bool]) -> str:
    return f"{sum(hits)}/{len(hits)}({sum(hits) * 100 / len(hits):.0f}%)" if hits else "-"


async def distances(
    lt: LongTermStore, embedder: Embedder, questions: list[dict[str, Any]], character: str | None
) -> str:
    """距離の上限を決める手がかり: 探したい記憶までの距離と、日常の一言にいちばん近い記憶の距離。

    この2つが離れているモデルほど、間に線を引きやすい。
    """
    near, daily = [], []
    for text, char, accept in [
        *((q["question"], q.get("character_id") or character, set(q["accept"])) for q in questions),
        *((d, character, None) for d in DAILY),
    ]:
        [vec] = await embedder.embed([text], query=True)
        # 上限をかけずに全件の距離を見る(2.0 はコサイン距離の最大)
        hits = lt.search_vector(
            vec,
            embedder.model,
            char,
            limit=1_000_000,
            max_distance=2.0,
            episodes=char is not None,
        )
        d = next((h.score for h in hits if accept is None or h.item_id in accept), None)
        if d is not None:
            (daily if accept is None else near).append(d)
    return (
        f"探したい記憶まで 中央値 {_mid(near)}・遠い方の1割 {_mid(near, 0.9)}、"
        f"日常の一言にいちばん近い記憶 中央値 {_mid(daily)}"
    )


def _mid(values: list[float], p: float = 0.5) -> str:
    if not values:
        return "-"
    s = sorted(values)
    return f"{s[min(len(s) - 1, round(p * (len(s) - 1)))]:.2f}"


# ---------------------------------------------------------------- 1つの埋め込みモデルで測る


async def prepare(db: Path, embedder: Embedder, progress: Callable[[int], None]) -> None:
    """写しの DB で、足りない埋め込み(別のモデルなら全件)を作る。

    「意味が近い」の線は今のモデルで張ったままにする(張り直しは重く、思い出しへの効きも小さい)。
    """
    lt = LongTermStore(db)
    done = 0
    while rows := lt.missing_embeddings(embedder.model, EMBED_BATCH):
        vectors = await embedder.embed([t for _, _, t in rows], timeout=EMBED_TIMEOUT)
        for (kind, item_id, _), vec in zip(rows, vectors, strict=True):
            lt.save_embedding(kind, item_id, embedder.model, vec)
        done += len(rows)
        progress(done)


async def measure(
    db: Path,
    embedder: Embedder | None,
    configs: list[tuple[str, dict[str, Any]]],
    questions: list[dict[str, Any]],
    character: str | None,
) -> tuple[list[Score], str]:
    """同じ埋め込みモデルの設定を順に回す。(設定ごとの結果, そのモデルの距離と速さ)。"""
    lt = LongTermStore(db)
    cached: CachedEmbedder | None = None
    note = "意味の検索なし(キーワードだけ)"
    if embedder is not None:
        cached = CachedEmbedder(embedder)
        # 先に全部の問いを埋め込む。Recaller は埋め込みの失敗を黙ってキーワード検索で補うので、
        # ここで失敗を見つけておかないと、壊れた数字をそのまま出してしまう
        texts = [*(q["question"] for q in questions), *DAILY]
        await cached.embed(texts, query=True, timeout=EMBED_TIMEOUT)
        note = await distances(lt, cached, questions, character)
        # 最初の1回はモデルの読み込みが入るので除く
        note += f"。1回の検索の埋め込み 中央値 {statistics.median(cached.query_ms[1:]):.0f} ms"
    scores = [
        await score(
            label,
            Recaller.from_config(lt, cached, cfg, timeout_sec=EMBED_TIMEOUT),
            questions,
            character,
        )
        for label, cfg in configs
    ]
    return scores, note


def main_character(db: Path) -> str | None:
    """出来事がいちばん多いキャラ。日常の一言は、このキャラに話しかけたものとして測る。"""
    with closing(sqlite3.connect(db)) as c:
        row = c.execute(
            "SELECT character_id FROM episodes WHERE status='active' AND character_id IS NOT NULL "
            "GROUP BY character_id ORDER BY COUNT(*) DESC LIMIT 1"
        ).fetchone()
    return None if row is None else str(row[0])


def memory_texts(db: Path) -> dict[str, str]:
    """記憶の ID → 文(判定を聞くときと、手元の結果に使う)。"""
    with closing(sqlite3.connect(db)) as c:
        return dict(
            c.execute(
                "SELECT id, label FROM mem_nodes UNION SELECT id, content FROM facts "
                "UNION SELECT id, summary FROM episodes"
            ).fetchall()
        )


# ---------------------------------------------------------------- ファイル


def read_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise SystemExit(f"{path} を読めません。直した所の書き方を確かめてください: {e}") from e


def write_yaml(path: Path, data: Any, note: str) -> None:
    body = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=1000)
    path.write_text(f"# {note}\n{body}", encoding="utf-8")


def load_questions(path: Path, known: set[str]) -> tuple[list[dict[str, Any]], int]:
    """問いを読む。(使える問い, 記憶が無くなっていて飛ばした数)。

    忘れた・消した・版が変わった記憶の問いは、どんな設定でも正解にならないので外す。
    """
    if not path.exists():
        raise SystemExit("問いがまだありません。先に recall_test.py make を実行してください")
    data = read_yaml(path)
    questions = [
        q
        for q in (data or {}).get("questions") or []
        if isinstance(q, dict) and str(q.get("question") or "").strip() and q.get("accept")
    ]
    usable = [q for q in questions if known & set(q["accept"])]
    if not usable:
        raise SystemExit(f"使える問いがありません: {path}")
    return usable, len(questions) - len(usable)


def active_ids(db: Path) -> set[str]:
    with closing(sqlite3.connect(db)) as c:
        return {r[0] for r in c.execute("SELECT id FROM mem_nodes WHERE status='active'")}


def load_judged(path: Path) -> dict[tuple[str, str], bool]:
    if not path.exists():
        return {}
    return {(str(r["phrase"]), str(r["id"])): bool(r["related"]) for r in read_yaml(path) or []}


def save_judged(path: Path, judged: dict[tuple[str, str], bool], texts: dict[str, str]) -> None:
    rows = [
        {"phrase": p, "memory": texts.get(x, "(もう無い記憶)"), "related": ok, "id": x}
        for (p, x), ok in sorted(judged.items())
    ]
    write_yaml(path, rows, "一言と記憶の組に関係があるか。違っていたら related を直してよい")


# ---------------------------------------------------------------- コマンド


class App:
    """コマンドで共通に使うもの(設定・置き場所・Ollama)。"""

    def __init__(self, data_dir: Path | None) -> None:
        self.settings = Settings.load(data_dir)
        if not self.settings.db_path.exists():
            raise SystemExit(f"記憶の DB が見つかりません: {self.settings.db_path}")
        self.memory_cfg: dict[str, Any] = self.settings.data["memory"]
        self.out = self.settings.data_dir / "recall_test"
        self.out.mkdir(parents=True, exist_ok=True)
        # 問い作りと判定は、人格を焼き込んだモデルではなく土台のモデルに頼む(評価セットと同じ)
        self.llm_model = str(self.settings.data["eval"]["judge"]["ollama_model"])
        self._llm = OpenAICompatClient(self.settings.llm_endpoint, self.llm_model, timeout_sec=300)

    async def ask(self, system: str, user: str) -> str:
        return await self._llm.complete_json(
            [{"role": "system", "content": system}, {"role": "user", "content": user}]
        )

    def embedder(self, model: str) -> OllamaEmbedder:
        return OllamaEmbedder(
            self.memory_cfg.get("embed_endpoint") or ollama_base(self.settings.llm_endpoint),
            model,
            timeout_sec=EMBED_TIMEOUT,
        )

    def snapshot(self, tmp: str, name: str) -> Path:
        """記憶の写し。古い版の DB なら、写しの方だけ今の版に上げる。"""
        path = Path(tmp) / name
        copy_db(self.settings.db_path, path)
        Store(path)
        return path


def _progress(what: str, total: int | None = None) -> Callable[[int], None]:
    end = f" / {total}" if total else ""
    return lambda n: print(f"\r{what}: {n}{end}", end="", file=sys.stderr, flush=True)


async def cmd_make(app: App, n: int, force: bool) -> int:
    path = app.out / "cases.yaml"
    if path.exists() and not force:
        print(f"問いはもうあります(作り直すなら --force。直した所は消えます): {path}")
        return 1
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        targets = pick_targets(app.snapshot(tmp, "copy.db"), n, date.today())
    if not targets:
        print("問いにできる記憶がまだありません。何日か話しかけてから試してください")
        return 1
    try:
        questions = await write_questions(targets, app.ask, _progress("問いを作成", len(targets)))
    except LLMUnavailableError as e:
        print(f"\n問いを作れませんでした: {e}", file=sys.stderr)
        return 1
    print(file=sys.stderr)
    write_yaml(
        path,
        {"made_at": date.today().isoformat(), "model": app.llm_model, "questions": questions},
        "思い出しテストの問い。おかしい問いは、question を直すか、その項目ごと消してよい",
    )
    close = sum(same_chars(q["question"], q["memory"]) >= MAX_SAME_CHARS for q in questions)
    print(f"問いを {len(questions)} 件作りました(うち {close} 件は記憶と同じ言葉が残っています)")
    print(f"おかしい問いは、ここで消すか直してください: {path}")
    return 0


async def compare(app: App, groups: list[tuple[str, list[tuple[str, dict[str, Any]]]]]) -> int:
    """埋め込みモデルごとの設定の組を回して、1つの表にする。最初の設定が基準。"""
    scores: list[Score] = []
    notes: list[str] = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        base = app.snapshot(tmp, "base.db")
        texts, character = memory_texts(base), main_character(base)
        questions, skipped = load_questions(app.out / "cases.yaml", active_ids(base))
        for i, (model, configs) in enumerate(groups):
            db = app.snapshot(tmp, f"{i}.db")
            embedder = app.embedder(model) if model else None
            try:
                if embedder is not None:
                    await prepare(db, embedder, _progress(f"{model} で埋め込みを作成"))
                got, note = await measure(db, embedder, configs, questions, character)
            except EmbedError as e:
                print(f"\n{model} は測れませんでした: {e}", file=sys.stderr)
                if i == 0:
                    return 1  # 基準が無いと比べられない
                notes.append(f"- {model}: 測れませんでした")
                continue
            finally:
                if embedder is not None:
                    await embedder.aclose()
            scores += got
            notes.append(f"- {model or 'なし'}: {note}")

    judged_path = app.out / "judged.yaml"
    judged = load_judged(judged_path)
    print("\n混ざりものを判定しています…", file=sys.stderr)
    try:
        await judge_daily(scores, judged, texts, app.ask)
    except LLMUnavailableError as e:
        # 採点そのものは済んでいるので、判定できなかった組は「未判定」と出して続ける
        print(f"判定を途中でやめました: {e}", file=sys.stderr)
    save_judged(judged_path, judged, texts)

    table = score_table(scores, questions, judged)
    if skipped:
        table = f"(元の記憶が無くなった問いを {skipped} 件除きました)\n" + table
    summary = "\n".join([f"# 思い出しテスト({date.today()})", "", table, "", "距離:", *notes])
    print(summary)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = save_run(app.out / "runs" / stamp, summary, scores, questions, texts)
    print(f"\n問いごとの結果(記憶の文が入るので手元だけ): {path}")
    return 0


def save_run(
    folder: Path,
    summary: str,
    scores: list[Score],
    questions: list[dict[str, Any]],
    texts: dict[str, str],
) -> Path:
    """数字の要約と、問い・一言ごとに何が入ったかを残す。"""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "summary.md").write_text(summary, encoding="utf-8")
    detail = [
        {
            "設定": s.label,
            "問い": [
                {
                    "問い": q["question"],
                    "探した記憶": q["memory"],
                    "入った": hit,
                    "入った記憶": [texts.get(x, x) for x in ids],
                }
                for q, hit, ids in zip(questions, s.hits, s.recalled, strict=True)
            ],
            "日常の一言": [
                {"一言": p, "入った記憶": [texts.get(x, x) for x in ids]}
                for p, ids in zip(DAILY, s.daily, strict=True)
            ],
        }
        for s in scores
    ]
    path = folder / "detail.json"
    path.write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def overrides(items: list[str]) -> dict[str, Any]:
    """--set を memory: の欄の上書きにする。思い出しに効かない項目は断る。"""
    try:
        data = parse_set(items)
    except ValueError as e:
        raise SystemExit(str(e)) from e
    memory = data.get("memory") if set(data) <= {"memory"} else None
    if not isinstance(memory, dict) or not memory.keys() <= RECALL_KEYS:
        names = "、".join(f"memory.{k}" for k in sorted(RECALL_KEYS))
        raise SystemExit(f"--set で変えられるのは {names} だけです")
    return memory


def variants(sets: list[str], each: bool) -> list[dict[str, Any]]:
    """比べる設定。each なら1つずつ変えたものと、全部変えたもの(どれが効いたかを分けて見る)。"""
    if not sets:
        return []
    everything = overrides(sets)
    if not each or len(sets) == 1:
        return [everything]
    return [*(overrides([s]) for s in sets), everything]


async def cmd_run(app: App, sets: list[str], each: bool = False) -> int:
    now = app.memory_cfg
    model = str(now["embed_model"] or "")
    groups = [(model, [("今の設定", now)])]
    for over in variants(sets, each):
        new = {**now, **over}
        entry = (", ".join(f"{k}={v}" for k, v in over.items()), new)
        if str(new["embed_model"] or "") == model:
            groups[0][1].append(entry)
        else:
            groups.append((str(new["embed_model"] or ""), [entry]))
    return await compare(app, groups)


async def cmd_models(app: App, models: list[str], dists: list[float]) -> int:
    now = app.memory_cfg
    current = str(now["embed_model"] or "")
    groups = []
    for model in dict.fromkeys([current, *models]):
        configs = [("今の設定", now)] if model == current else []
        configs += [
            (f"{model} / 距離 {d}", {**now, "embed_model": model, "recall_max_distance": d})
            for d in dists
            if not (model == current and d == float(now["recall_max_distance"]))
        ]
        groups.append((model, configs))
    return await compare(app, groups)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # Windows の画面でも日本語を出す
    ap = argparse.ArgumentParser(description="思い出しテスト(探したい記憶が枠に入るか)")
    ap.add_argument("--data-dir", type=Path, help="アプリのデータの場所(ふだんは不要)")
    sub = ap.add_subparsers(dest="command", required=True)
    make = sub.add_parser("make", help="実際の記憶から問いを作る")
    make.add_argument("--n", type=int, default=30, help="問いの数")
    make.add_argument("--force", action="store_true", help="今ある問いを捨てて作り直す")
    run = sub.add_parser("run", help="今の設定(と --set で変えた設定)で採点する")
    run.add_argument("--set", action="append", default=[], metavar="memory.項目=値")
    run.add_argument("--each", action="store_true", help="--set を1つずつ試し、最後に全部試す")
    models = sub.add_parser("models", help="埋め込みモデルを比べる")
    models.add_argument("models", nargs="+")
    models.add_argument("--distances", type=float, nargs="+", default=list(DISTANCES))
    args = ap.parse_args()

    app = App(args.data_dir)
    if args.command == "make":
        return asyncio.run(cmd_make(app, args.n, args.force))
    if args.command == "run":
        return asyncio.run(cmd_run(app, args.set, args.each))
    return asyncio.run(cmd_models(app, args.models, args.distances))


if __name__ == "__main__":
    raise SystemExit(main())
