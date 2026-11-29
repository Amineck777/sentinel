"""話題のまとまり(記憶のグラフ 段階5「自分で整理する」の後半。設計書 §6「夜の整理」)。

記憶のグラフの点と線から、よくつながっている点の集まり(コミュニティ)を NetworkX で見つけ、
LLM に短い名前を付けさせる(「Python の勉強」「田中さんと仕事」など)。
グラフの画面で、話題ごとに色分けして見るのに使う。

- 見つけ方: Louvain 法(つながりの密な集まりに分ける定番の方法)。線の重みは関係の種類と確かさ
- 時間の順(precedes)と版の置き換え(supersedes)の線は使わない。隣の会話・古い版は
  話題が同じとは限らない(段階4の「たどらない線」と同じ考え)
- 前回とほぼ同じまとまり(メンバーの重なりが半分以上)は、前回の名前と色を使い続ける。
  LLM に聞くのは新しいまとまりだけ(GPU を毎回使わない。色も毎回変わらない)
- 毎回作り直す二次記録(mem_topics / mem_topic_members)。取り消しの記録には残さない
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sentinel_core.llm.client import LLMClient
from sentinel_core.memory import graph
from sentinel_core.memory.store import now_iso

log = logging.getLogger("sentinel.memory")

# 線の種類ごとの重み(まとまりを見つけるとき)。ここに無い線は使わない
TOPIC_EDGE_WEIGHT = {
    "causes": 1.0,
    "part_of": 1.0,
    "develops_into": 1.0,
    "depends_on": 1.0,
    "related_to": 0.8,
    "mentions": 0.5,  # 出来事 → 出てきた事実・もの。会話には別の話題も混ざるので弱め
    "similar_to": 0.5,
}
# AI の推測の線(まだ確かめていない)は弱める(思い出しの inferred_weight と同じ考え)
INFERRED_WEIGHT = 0.5
# Louvain 法の乱数の種。同じグラフなら毎回同じ分け方になる(色や名前が揺れない)
SEED = 0
# 名前を付けるときに LLM に見せる、まとまりの中の記憶の数と、1つの文の長さの上限
MAX_LABELS = 8
MAX_LABEL_CHARS = 40
# 1回の LLM 呼び出しで名前を付けるまとまりの数
TOPICS_PER_CALL = 10
MAX_NAME_CHARS = 16
# 前回のまとまりと「同じ」とみなす、メンバーの重なり(Jaccard 係数 = 共通 ÷ 合わせた数)
REUSE_OVERLAP = 0.5
# 画面の色の数(これより多い話題は色なし = 灰色)
N_COLORS = 12

TOPIC_SYSTEM = """あなたは記憶の整理係です。キャラクターは演じません。
記憶のまとまりのそれぞれに、内容を表す短い名前(2〜12文字の日本語)を付け、JSON だけで答えてください。

決まり:
- まとまりの中の記憶に共通する話題を名前にする(「Python の勉強」「田中さんと仕事」など)
- 人の名前や物の名前が中心なら、それを入れる
- 「マスターの〜」「〜について」は付けない(短くする)

出力の形:
{"names": [{"topic": 1, "name": "..."}]}
"""


@dataclass
class Group:
    """見つけたまとまり1つ。members は中心に近い順。"""

    members: list[str]
    labels: list[str]  # LLM に見せる記憶の文(中心に近い順)
    reuse: dict[str, Any] | None = None  # 前回の同じまとまり(id, label, color, named_by)
    name: str | None = None
    named_by: str = "llm"


class TopicError(ValueError):
    """LLM の出力から名前を読み取れなかった。"""


def find_groups(c: sqlite3.Connection, min_size: int, max_topics: int) -> list[Group]:
    """使っている点と線から、まとまりを見つける(大きい順に max_topics 個まで)。

    NetworkX は関数の中で読み込む(入っていない環境でも、コアの起動は止めない)。
    """
    import networkx as nx  # 段階5で足した依存。純 Python で、配布(PyInstaller)が楽

    nodes = {
        r["id"]: (str(r["label"]), str(r["kind"]), float(r["importance"] or 0))
        for r in c.execute(
            "SELECT id, label, kind, importance FROM mem_nodes WHERE status='active'"
        )
    }
    g = nx.Graph()
    for r in c.execute(
        "SELECT src, dst, type, origin, confidence FROM mem_edges WHERE status='active'"
    ):
        w = TOPIC_EDGE_WEIGHT.get(r["type"])
        if w is None or r["src"] not in nodes or r["dst"] not in nodes or r["src"] == r["dst"]:
            continue
        w *= float(r["confidence"] or 0)
        if r["origin"] == "inferred":
            w *= INFERRED_WEIGHT
        if w <= 0:
            continue
        # 同じ2点の間に線が何本もあれば、重みを足す(つながりが強い)
        prev = g.get_edge_data(r["src"], r["dst"], {}).get("weight", 0.0)
        g.add_edge(r["src"], r["dst"], weight=prev + w)
    if g.number_of_edges() == 0:
        return []
    comms = nx.community.louvain_communities(g, weight="weight", seed=SEED)
    groups: list[Group] = []
    for comm in comms:
        if len(comm) < min_size:
            continue
        sub = g.subgraph(comm)
        # 中心に近い順 = まとまりの中でのつながりの強さ(重みの合計)→ 重要度 → ID(順を決めるため)
        members = sorted(
            comm, key=lambda n: (-sub.degree(n, weight="weight"), -nodes[n][2], str(n))
        )
        groups.append(Group(members=members, labels=_labels(members, nodes)))
    groups.sort(key=lambda gr: (-len(gr.members), gr.members[0]))
    return groups[:max_topics]


def _labels(members: Sequence[str], nodes: dict[str, tuple[str, str, float]]) -> list[str]:
    """LLM に見せる文。もの・事実を先に(短くて話題が分かりやすい)、出来事は後ろ。"""
    order = sorted(range(len(members)), key=lambda i: (nodes[members[i]][1] == "episode", i))
    out = []
    for i in order[:MAX_LABELS]:
        text = nodes[members[i]][0]
        out.append(text if len(text) <= MAX_LABEL_CHARS else text[: MAX_LABEL_CHARS - 1] + "…")
    return out


def match_previous(c: sqlite3.Connection, groups: Sequence[Group]) -> None:
    """前回のまとまりとメンバーが半分以上重なるなら、その名前と色を使い続ける(group.reuse)。"""
    prev: dict[str, set[str]] = {}
    for r in c.execute("SELECT topic_id, node_id FROM mem_topic_members"):
        prev.setdefault(r["topic_id"], set()).add(r["node_id"])
    info = {r["id"]: dict(r) for r in c.execute("SELECT * FROM mem_topics")}
    scored = []
    for gi, gr in enumerate(groups):
        mine = set(gr.members)
        for tid, theirs in prev.items():
            overlap = len(mine & theirs) / len(mine | theirs)
            if overlap >= REUSE_OVERLAP and tid in info:
                scored.append((overlap, gi, tid))
    used_groups: set[int] = set()
    used_topics: set[str] = set()
    for _, gi, tid in sorted(scored, reverse=True):  # 重なりの大きい組から
        if gi in used_groups or tid in used_topics:
            continue
        groups[gi].reuse = info[tid]
        used_groups.add(gi)
        used_topics.add(tid)


def build_messages(groups: Sequence[Group]) -> list[dict[str, str]]:
    blocks = []
    for i, gr in enumerate(groups, start=1):
        blocks.append(f"[{i}]\n" + "\n".join(f"    - {t}" for t in gr.labels))
    user = "## 記憶のまとまり\n" + "\n".join(blocks)
    return [{"role": "system", "content": TOPIC_SYSTEM}, {"role": "user", "content": user}]


async def name_groups(llm: LLMClient, groups: Sequence[Group], model: str | None) -> dict[int, str]:
    """まとまりに名前を付けさせる。{まとまりの番号(0から): 名前}。"""
    if not groups:
        return {}
    messages = build_messages(groups)
    complete_json = getattr(llm, "complete_json", None)
    if complete_json is not None:
        text = await complete_json(messages, model=model)
    else:
        text = "".join([d async for d in llm.stream_chat(messages, model=model)])
    return parse_names(text, len(groups))


def parse_names(text: str, n: int) -> dict[int, str]:
    """LLM の出力を読む。範囲外の番号・空の名前は捨て、長すぎる名前は切る。"""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise TopicError(f"JSON が見つかりません: {text[:80]!r}")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as e:
        raise TopicError(f"JSON として読めません: {e}") from e
    items = data.get("names") if isinstance(data, dict) else None
    out: dict[int, str] = {}
    for x in items if isinstance(items, list) else []:
        if not isinstance(x, dict):
            continue
        i = x.get("topic")
        name = str(x.get("name") or "").strip().strip("「」\"'")
        if isinstance(i, int) and 1 <= i <= n and name and i - 1 not in out:
            out[i - 1] = name[:MAX_NAME_CHARS]
    return out


def fallback_name(c: sqlite3.Connection, gr: Group) -> str:
    """LLM が名前を付けられなかったとき: 中心に近い「もの」の名前、無ければ文の書き出し。"""
    for nid in gr.members:
        row = c.execute("SELECT kind, label FROM mem_nodes WHERE id=?", (nid,)).fetchone()
        if row is not None and row["kind"] in graph.ENTITY_KINDS:
            return f"{row['label']}のまわり"[:MAX_NAME_CHARS]
    head = gr.labels[0] if gr.labels else "話題"
    return (head[:10] + "…など") if len(head) > 10 else f"{head}など"


def save(c: sqlite3.Connection, groups: Sequence[Group], run_id: str, model: str) -> int:
    """まとまりを全部入れ替える。前回と同じまとまりは ID と色を引き継ぐ。保存した数を返す。

    名前を付けている間に完全に削除された点は外す(4つ未満になっても、そのまま残す。次の回で直る)。
    """
    now = now_iso()
    alive = {r[0] for r in c.execute("SELECT id FROM mem_nodes WHERE status='active'")}
    colors = {int(gr.reuse["color"]) for gr in groups if gr.reuse and gr.reuse["color"] is not None}
    free = [i for i in range(N_COLORS) if i not in colors]
    c.execute("DELETE FROM mem_topic_members")
    c.execute("DELETE FROM mem_topics")
    saved = 0
    used: set[str] = set()  # 同じ名前の話題が2つあると見分けられないので、2つ目から番号を付ける
    for gr in groups:
        members = [m for m in gr.members if m in alive]
        if not members:
            continue
        if gr.reuse:
            tid = str(gr.reuse["id"])
            color = gr.reuse["color"]
            created = str(gr.reuse["created_at"])
        else:
            tid = graph.new_id()
            color = free.pop(0) if free else None
            created = now
        if gr.name is None and gr.reuse:  # 前回の名前を使い続ける
            label, named_by = str(gr.reuse["label"]), str(gr.reuse["named_by"])
        else:
            label, named_by = gr.name or "話題", gr.named_by
        base, n = label, 2
        while label in used:
            label, n = f"{base}({n})", n + 1
        used.add(label)
        c.execute(
            "INSERT INTO mem_topics(id,label,size,color,named_by,model,run_id,created_at,"
            "updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (tid, label, len(members), color, named_by, model, run_id, created, now),
        )
        for rank, nid in enumerate(members):
            c.execute(
                "INSERT OR IGNORE INTO mem_topic_members(node_id,topic_id,rank) VALUES(?,?,?)",
                (nid, tid, rank),
            )
        saved += 1
    return saved
