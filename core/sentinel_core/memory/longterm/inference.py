"""関係の推測の候補(記憶のグラフ 段階3)と、整理係の候補探し(近い組)。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from sentinel_core.memory import graph
from sentinel_core.memory.longterm.base import StoreBase
from sentinel_core.memory.longterm.vectors import cosine_distance, pack_vector, unpack_vector


class InferenceMixin(StoreBase):
    """LongTermStore の一部。関係の推測の候補(記憶のグラフ 段階3)と、整理係の候補探し(近い組)。"""

    # --- 関係の推測(記憶のグラフ 段階3) ---
    def nodes_to_infer(self, model: str, limit: int) -> list[tuple[str, str, str, list[float]]]:
        """まだ関係を推測していない有効な記憶(ID, kind, 文, 埋め込み)。古い順。

        埋め込みが無いものは待つ(近い記憶を探せないため)。
        """
        with self._tx() as c:
            rows = c.execute(
                "SELECT n.id, n.kind, n.label, e.embedding FROM mem_nodes n "
                "JOIN memory_embeddings e ON e.item_id=n.id AND e.model=? "
                "WHERE n.status='active' AND n.inferred_model IS NOT ? "
                "ORDER BY n.created_at, n.rowid LIMIT ?",
                (model, model, limit),
            ).fetchall()
        return [(r[0], r[1], r[2], unpack_vector(r[3])) for r in rows]

    def infer_candidates(
        self,
        node_id: str,
        vec: Sequence[float],
        model: str,
        *,
        also: Sequence[str] = (),
        limit: int,
        max_distance: float,
    ) -> list[tuple[str, str, str, float]]:
        """関係を聞く相手の候補(ID, kind, 文, 距離)。近い順に limit 件まで。

        相手は「推測を済ませた記憶」と also(同じ回で先に聞く記憶)だけ。
        こうすると、どの組も、後から来た方を処理するときに一度だけ聞かれる。
        何かの線がある組(却下した推測も含む)は聞かない。
        """
        params = {
            "model": model,
            "dim": len(vec),
            "also": json.dumps(list(also)),
            "q": pack_vector(vec),
        }
        where = (
            "FROM memory_embeddings e JOIN mem_nodes n ON n.id=e.item_id "
            "WHERE e.model=:model AND e.dim=:dim AND n.status='active' "
            "AND (n.inferred_model IS :model OR n.id IN (SELECT value FROM json_each(:also)))"
        )
        with self._vec_tx() as (c, ok):
            if ok:
                rows = [
                    (r[0], r[1], r[2], float(r[3]))
                    for r in c.execute(
                        "SELECT n.id, n.kind, n.label, "
                        f"vec_distance_cosine(e.embedding, :q) AS d {where} ORDER BY d LIMIT :lim",
                        {**params, "lim": limit * 3 + 1},
                    )
                ]
            else:
                rows = sorted(
                    (
                        (r[0], r[1], r[2], cosine_distance(vec, unpack_vector(r[3])))
                        for r in c.execute(
                            f"SELECT n.id, n.kind, n.label, e.embedding {where}", params
                        )
                    ),
                    key=lambda x: x[3],
                )[: limit * 3 + 1]
            out: list[tuple[str, str, str, float]] = []
            for nid, kind, text, d in rows:
                if len(out) >= limit or d > max_distance:
                    break
                if nid == node_id or graph.has_edge(c, node_id, nid):
                    continue
                out.append((nid, kind, text, d))
        return out

    def close_pairs(
        self,
        model: str,
        kinds: Sequence[str],
        *,
        max_distance: float,
        same_kind: bool = False,
        limit: int = 500,
    ) -> list[tuple[str, str, float]]:
        """埋め込みの距離が max_distance 以下の、使っている記憶の組 (ID, ID, 距離)。近い順。

        記憶の整理(段階5)で、重複や食い違いの候補を探すのに使う。ID は小さい方を先にそろえる。
        sqlite-vec があれば SQL の中で全部の組の距離を測る(数千件でも数秒)。
        無ければ Python で測る(遅いので、記憶が増えたら sqlite-vec を入れる)。
        """
        marks = ",".join("?" * len(kinds))
        base = (
            "FROM memory_embeddings a JOIN memory_embeddings b "
            "ON a.item_id < b.item_id AND b.model=a.model AND b.dim=a.dim "
            "JOIN mem_nodes na ON na.id=a.item_id JOIN mem_nodes nb ON nb.id=b.item_id "
            f"WHERE a.model=? AND na.status='active' AND nb.status='active' "
            f"AND na.kind IN ({marks}) AND nb.kind IN ({marks}) "
            + ("AND na.kind=nb.kind " if same_kind else "")
        )
        params: list[Any] = [model, *kinds, *kinds]
        with self._vec_tx() as (c, ok):
            if ok:
                rows = [
                    (str(r[0]), str(r[1]), float(r[2]))
                    for r in c.execute(
                        "SELECT a.item_id, b.item_id, "
                        f"vec_distance_cosine(a.embedding, b.embedding) AS d {base}"
                        "AND d <= ? ORDER BY d LIMIT ?",
                        [*params, max_distance, limit],
                    )
                ]
            else:
                rows = []
                for r in c.execute(
                    f"SELECT a.item_id, b.item_id, a.embedding, b.embedding {base}", params
                ):
                    d = cosine_distance(unpack_vector(r[2]), unpack_vector(r[3]))
                    if d <= max_distance:
                        rows.append((str(r[0]), str(r[1]), d))
                rows = sorted(rows, key=lambda x: x[2])[:limit]
        return rows

    def save_inferred(
        self,
        batch: graph.Batch,
        relations: Sequence[Any],
        done_ids: Sequence[str],
        model: str,
    ) -> int:
        """推測した関係を線にし、聞き終えた記憶に印を付ける。足した線の数を返す。

        relations は inferrer.Relation の並び。保存の直前にも線の有無を確かめる
        (聞いている間に、マスターが別の線を張ったり却下したりしているかもしれないため)。
        """
        added = 0
        with self._tx() as c:
            for r in relations:
                alive = c.execute(
                    "SELECT COUNT(*) FROM mem_nodes WHERE id IN (?,?) AND status='active'",
                    (r.src, r.dst),
                ).fetchone()[0]
                if alive < 2 or graph.has_edge(c, r.src, r.dst):
                    continue
                graph.add_edge(
                    c,
                    batch,
                    r.src,
                    r.dst,
                    r.type,
                    origin="inferred",
                    confidence=r.confidence,
                    rationale=r.reason,
                )
                added += 1
            c.executemany(
                "UPDATE mem_nodes SET inferred_model=? WHERE id=?",
                [(model, i) for i in done_ids],
            )
        return added
