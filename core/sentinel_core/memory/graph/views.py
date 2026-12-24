"""記憶の窓の「読む」操作: グラフ、一覧、詳細(移り変わり)、参照履歴(段階4)。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from sentinel_core.db import json_str_list
from sentinel_core.memory.graph.base import (
    _ENTITY_IN,
    _PREVIEW_CHARS,
    GraphError,
    NotFoundError,
    _check_type,
    _item_type_of,
    _table,
    aliases_of,
    connect,
)
from sentinel_core.memory.graph.dates import _period, _when_key
from sentinel_core.memory.graph.revisions import snapshot
from sentinel_core.memory.longterm.models import FACT_CATEGORIES

# 分類で並べるときの順。英語の名前の ABC 順ではなく、画面の選択肢と同じ順にする
_CATEGORY_ORDER = (
    "CASE x.category "
    + " ".join(f"WHEN '{name}' THEN {i}" for i, name in enumerate(FACT_CATEGORIES))
    + f" ELSE {len(FACT_CATEGORIES)} END"
)

# 一覧の並べ替えに使える項目 → SQL の式。画面から来た文字はここで引くだけで、SQL には混ぜない。
# それぞれ先頭が既定(事実・出来事は新しい順、ものは話に出た回数の順)
SORTS: dict[str, dict[str, str]] = {
    "fact": {
        "created": "x.created_at",  # 覚えた日
        "updated": "x.updated_at",  # 直した日
        "valid_from": "x.valid_from",  # いつから正しいか(分からないものは空)
        "importance": "x.importance",
        "category": _CATEGORY_ORDER,
    },
    "episode": {
        "created": "x.ended_at",  # 起きた日(会話が終わった時刻)
        "importance": "x.importance",
    },
    "entity": {
        "importance": "n.importance",  # 話に出た回数が多いほど高い
        "created": "n.created_at",  # 初めて出た日
        "updated": "n.updated_at",  # 最近出た日
        "name": "n.label",
    },
}


def _order_by(item_type: str, sort: str | None, desc: bool, alias: str) -> str:
    """ORDER BY の中身。値が無いもの(いつからが分からない事実など)は、どちら向きでも最後に置く。

    同じ値のときは新しい順。ただし日付で古い順にしたときは、同じ秒に覚えたものも古い順にする。
    """
    sorts = SORTS[item_type]
    key = sort or next(iter(sorts))
    if key not in sorts:
        raise GraphError(f"{item_type} の並べ替えは {' / '.join(sorts)} のどれかです")
    expr = sorts[key]
    direction = "DESC" if desc else "ASC"
    tie = direction if key in ("created", "updated") else "DESC"
    return f"({expr}) IS NULL, {expr} {direction}, {alias}.rowid {tie}"


class ViewsMixin:
    """MemoryGraph の一部。記憶の窓の「読む」操作。"""

    _path: Path

    def graph(self, status: str = "active", limit: int = 2000) -> dict[str, Any]:
        """グラフの画面に渡す点と線。重要度の高い順に limit 件までの点と、その点どうしの線。

        status=active なら使っている記憶だけ。all なら忘れた・古い版も(画面で薄く描く)。
        """
        where = "" if status == "all" else "WHERE n.status='active'"
        with connect(self._path) as c:
            total = c.execute(f"SELECT COUNT(*) FROM mem_nodes n {where}").fetchone()[0]
            nodes = [
                dict(r)
                for r in c.execute(
                    "SELECT n.id, n.kind, n.label, n.origin, n.confidence, n.importance, n.status, "
                    "n.character_id, n.valid_from, n.valid_to, n.created_at, n.updated_at, "
                    "f.category, f.pinned, f.valid_to AS changed_at, "
                    # 出来事の種類(normal / milestone = 関係の節目。ADR 0118)。グラフで色を分ける
                    "ep.kind AS episode_kind "
                    "FROM mem_nodes n LEFT JOIN facts f ON f.id=n.id "
                    f"LEFT JOIN episodes ep ON ep.id=n.id {where} "
                    "ORDER BY n.importance DESC, n.updated_at DESC LIMIT ?",
                    (limit,),
                )
            ]
            ids = {n["id"] for n in nodes}
            edges = [
                dict(r)
                for r in c.execute(
                    "SELECT id, src, dst, type, weight, confidence, origin, status, rationale "
                    "FROM mem_edges WHERE status='active'"
                )
                if r["src"] in ids and r["dst"] in ids
            ]
            # ものの別名も渡す(グラフの検索で「田中部長」から「田中さん」を光らせるため)
            aliases: dict[str, list[str]] = {}
            for r in c.execute("SELECT node_id, alias FROM mem_aliases ORDER BY alias"):
                if r["node_id"] in ids:
                    aliases.setdefault(r["node_id"], []).append(r["alias"])
        degree: dict[str, int] = {}
        for e in edges:
            degree[e["src"]] = degree.get(e["src"], 0) + 1
            degree[e["dst"]] = degree.get(e["dst"], 0) + 1
        with connect(self._path) as c:
            # 話題のまとまり(段階5)。整理係が作る。まだ無ければ空
            member = {
                r["node_id"]: r["topic_id"]
                for r in c.execute("SELECT node_id, topic_id FROM mem_topic_members")
            }
            topics = [
                dict(r)
                for r in c.execute(
                    "SELECT id, label, size, color, named_by, updated_at FROM mem_topics "
                    "ORDER BY size DESC, label"
                )
            ]
        for n in nodes:
            n["degree"] = degree.get(n["id"], 0)
            n["aliases"] = aliases.get(n["id"], [])
            n["topic_id"] = member.get(n["id"])
            n["period_from"], n["period_to"], n["on_timeline"] = _period(n)
            n.pop("changed_at", None)
        return {"nodes": nodes, "edges": edges, "total": total, "topics": topics}

    # --- 読む ---
    def list_items(
        self,
        item_type: str,
        status: str = "active",
        limit: int = 500,
        sort: str | None = None,
        desc: bool = True,
    ) -> list[dict[str, Any]]:
        """一覧。status は active / archived(しまった)/ forgotten / superseded / all。

        sort は SORTS の項目(None なら種類ごとの既定)、desc は大きい・新しい順か。
        並べ替えを画面ではなくここで行うのは、limit で切る前に並べないと、件数が多いときに
        「いちばん古い記憶」や「いちばん大事な記憶」が一覧から漏れるため。
        entity(もの)は、別名とつながりの数を付けて返す。
        """
        if _check_type(item_type) == "entity":
            return self._list_entities(status, limit, sort, desc)
        table = _table(item_type)
        # しまった記憶は行の status が active のままなので、ノードの status で絞る
        where = "" if status == "all" else "WHERE COALESCE(n.status, x.status)=:status"
        order = _order_by(item_type, sort, desc, "x")
        with connect(self._path) as c:
            rows = c.execute(
                f"SELECT x.*, n.origin FROM {table} x LEFT JOIN mem_nodes n ON n.id=x.id "
                f"{where} ORDER BY {order} LIMIT :limit",
                {"status": status, "limit": limit},
            ).fetchall()
        return [dict(r) for r in rows]

    def _list_entities(
        self, status: str, limit: int, sort: str | None = None, desc: bool = True
    ) -> list[dict[str, Any]]:
        order = _order_by("entity", sort, desc, "n")
        where = "" if status == "all" else "AND n.status=:status"
        with connect(self._path) as c:
            rows = [
                dict(r)
                for r in c.execute(
                    "SELECT n.*, (SELECT COUNT(*) FROM mem_edges e WHERE e.status='active' "
                    "AND (e.src=n.id OR e.dst=n.id)) AS degree FROM mem_nodes n "
                    f"WHERE n.kind IN ({_ENTITY_IN}) {where} "
                    f"ORDER BY {order} LIMIT :limit",
                    {"status": status, "limit": limit},
                )
            ]
            for r in rows:
                r["aliases"] = aliases_of(c, r["id"])
        return rows

    def get_item(self, item_type: str, item_id: str) -> dict[str, Any]:
        """1件の詳細: 中身、ノードの origin、つながり(エッジ)、変更の記録。"""
        with connect(self._path) as c:
            item = snapshot(c, _check_type(item_type), item_id)
            if item is None:
                raise NotFoundError("その記憶は見つかりません")
            edges = [
                dict(r)
                for r in c.execute(
                    "SELECT e.*, s.label AS src_label, d.label AS dst_label, s.kind AS src_kind, "
                    "d.kind AS dst_kind FROM mem_edges e "
                    "LEFT JOIN mem_nodes s ON s.id=e.src LEFT JOIN mem_nodes d ON d.id=e.dst "
                    # 却下した推測は見せない(同じ推測を繰り返さないための印として残っている)
                    "WHERE (e.src=? OR e.dst=?) AND e.status<>'rejected' ORDER BY e.rowid",
                    (item_id, item_id),
                )
            ]
            history = self._history(c, item_id)
            versions = _versions(c, item_id) if item_type == "fact" else []
        return {"item": item, "edges": edges, "history": history, "versions": versions}

    @staticmethod
    def _history(c: sqlite3.Connection, item_id: str) -> list[dict[str, Any]]:
        out = []
        for r in c.execute(
            "SELECT * FROM mem_revisions WHERE item_id=? ORDER BY rowid", (item_id,)
        ):
            d = dict(r)
            d["before"] = None if d.pop("before_json") is None else json.loads(r["before_json"])
            d["after"] = None if d.pop("after_json") is None else json.loads(r["after_json"])
            out.append(d)
        return out

    # --- 参照履歴(段階4): 返答ごとに、何を思い出したか ---
    def recall_turns(self, limit: int = 50) -> list[dict[str, Any]]:
        """最近の返答(新しい順)と、思い出した記憶の数。参照履歴の一覧に使う。

        マスターの発言と返答の文は、短くして付ける(会話の原文を完全に削除したものは None)。
        """
        with connect(self._path) as c:
            rows = [
                dict(r)
                for r in c.execute(
                    f"{_TURN_SELECT} ORDER BY t.rowid DESC LIMIT ?",
                    (limit,),
                )
            ]
            for r in rows:
                counts = dict(
                    c.execute(
                        "SELECT slot, COUNT(*) FROM recall_traces WHERE turn_id=? GROUP BY slot",
                        (r["id"],),
                    ).fetchall()
                )
                _turn_texts(r, _PREVIEW_CHARS)
                # 手元の資料(知識)は記憶ではないので、別に数える
                r["n_knowledge"] = counts.pop("knowledge", 0)
                traced = sum(counts.values())
                # 段階4より前の返答は、なぜ入れたかの記録が無い(入れた記憶の ID だけある)
                r["traced"] = traced > 0
                r["n_items"] = traced or len(json_str_list(r.pop("recalled")))
                r["n_related"] = counts.get("related", 0)
        return rows

    def recall_trace(self, turn_id: str) -> dict[str, Any]:
        """返答1回で思い出した記憶と、その道すじ(どの種から、どの線を通ったか)。

        グラフで光らせる点(nodes)と線(edges)も返す。後から忘れた記憶は status で分かり、
        完全に削除した記憶は status = deleted(文は無い)になる。
        """
        with connect(self._path) as c:
            row = c.execute(f"{_TURN_SELECT} WHERE t.id=?", (turn_id,)).fetchone()
            if row is None:
                raise NotFoundError("その返答の記録は見つかりません")
            turn = dict(row)
            recalled = json_str_list(turn.pop("recalled"))
            _turn_texts(turn, 400)
            items = [
                dict(r)
                for r in c.execute(
                    "SELECT position, item_type, item_id, slot, score, seed_id, via_id, edge_type, "
                    "edge_ids FROM recall_traces WHERE turn_id=? ORDER BY position",
                    (turn_id,),
                )
            ]
            turn["traced"] = bool(items)
            if not items:
                # 段階4より前の返答: 入れた記憶の ID だけから作る(枠と道すじは分からない)
                items = [
                    {"position": i, "item_id": x, "slot": "unknown", "edge_ids": "[]"}
                    for i, x in enumerate(recalled)
                ]
            edge_ids: list[str] = []
            for it in items:
                it["edge_ids"] = json_str_list(it["edge_ids"])
                edge_ids += [e for e in it["edge_ids"] if e not in edge_ids]
                if it["slot"] == "knowledge":
                    node = _knowledge_brief(c, it["item_id"])
                else:
                    node = _node_brief(c, it["item_id"])
                it.update(label=node["label"], kind=node["kind"], status=node["status"])
                it.setdefault("item_type", _item_type_of(node["kind"]))
                for side in ("seed", "via"):
                    nid = it.get(f"{side}_id")
                    it[f"{side}_label"] = _node_brief(c, nid)["label"] if nid else None
            edges = [
                dict(r)
                for e in edge_ids
                for r in c.execute(
                    "SELECT id, src, dst, type, origin, confidence, status FROM mem_edges "
                    "WHERE id=?",
                    (e,),
                )
            ]
        nodes = {it["item_id"] for it in items if it["slot"] != "knowledge"}
        seeds = {it["seed_id"] for it in items if it.get("seed_id")}
        vias = {it["via_id"] for it in items if it.get("via_id")}
        return {
            "turn": turn,
            "items": items,
            "edges": edges,
            "nodes": sorted(nodes | seeds | vias),
            "seeds": sorted(seeds),
        }


# 移り変わりで見せる版の数の上限(訂正が何十回も続いても画面が埋まらないように)
_MAX_VERSIONS = 30


def _versions(c: sqlite3.Connection, fact_id: str) -> list[dict[str, Any]]:
    """事実の版のつながり(置き換えの前後)を、古い順に。版が1つだけなら空(段階6)。

    ended は、その版が終わった理由: changed = 状況が変わった(その時は正しかった)/
    corrected = 間違いだった・まとめた / None = 今の版(または忘れた)。
    """
    seen: dict[str, dict[str, Any]] = {}
    todo = [fact_id]
    while todo and len(seen) < _MAX_VERSIONS:
        fid = todo.pop()
        if fid in seen:
            continue
        row = c.execute("SELECT * FROM facts WHERE id=?", (fid,)).fetchone()
        if row is None:
            continue
        seen[fid] = dict(row)
        if row["superseded_by"]:
            todo.append(row["superseded_by"])
        todo.extend(r[0] for r in c.execute("SELECT id FROM facts WHERE superseded_by=?", (fid,)))
    if len(seen) < 2:
        return []

    # 並べ方: 置き換えのつながりで、今の版から何段さかのぼるか(遠いほど古い)。
    # 同じ段なら(まとめた版が2つあるときなど)「いつから」の順。間違いを直した版は
    # 「いつから」を引き継ぐので、日付だけでは前後が決まらない
    def steps(r: dict[str, Any]) -> int:
        n, cur = 0, r
        while cur.get("superseded_by") in seen and n < _MAX_VERSIONS:
            cur, n = seen[cur["superseded_by"]], n + 1
        return n

    out = []
    for r in sorted(seen.values(), key=lambda r: (-steps(r), _when_key(r))):
        ended = None
        if r["status"] == "superseded":
            ended = "changed" if r["valid_to"] else "corrected"
        out.append(
            {
                "id": r["id"],
                "content": r["content"],
                "status": r["status"],
                "valid_from": r["valid_from"],
                "valid_to": r["valid_to"],
                "created_at": r["created_at"],
                "ended": ended,
                "current": r["id"] == fact_id,
            }
        )
    return out


# 参照履歴の返答1件。マスターの発言(手がかり)と返答の文は messages から引く
_TURN_SELECT = (
    "SELECT t.id, t.session_id, t.character_id, t.model, t.started_at, t.total_ms, t.error, "
    "t.prompt_version, t.recalled_ids AS recalled, t.query_message_id, t.message_id, "
    "q.content AS query, m.content AS reply FROM turn_logs t "
    "LEFT JOIN messages q ON q.id=t.query_message_id LEFT JOIN messages m ON m.id=t.message_id"
)


def _turn_texts(turn: dict[str, Any], limit: int) -> None:
    """発言と返答の文を短くする。"""
    for key in ("query", "reply"):
        text = turn.get(key)
        if text and len(text) > limit:
            turn[key] = text[: limit - 1] + "…"


def _knowledge_brief(c: sqlite3.Connection, chunk_id: str) -> dict[str, Any]:
    """手元の資料の塊1つ(題名 › 見出し)。読み直して中身が変わっていれば deleted。"""
    row = c.execute(
        "SELECT d.title, k.heading FROM knowledge_chunks k "
        "JOIN knowledge_docs d ON d.id=k.doc_id WHERE k.id=?",
        (chunk_id,),
    ).fetchone()
    if row is None:
        return {"kind": None, "label": None, "status": "deleted"}
    return {"kind": None, "label": " › ".join(x for x in row if x), "status": "active"}


def _node_brief(c: sqlite3.Connection, node_id: str) -> dict[str, Any]:
    row = c.execute("SELECT kind, label, status FROM mem_nodes WHERE id=?", (node_id,)).fetchone()
    if row is None:
        return {"kind": None, "label": None, "status": "deleted"}
    return dict(row)
