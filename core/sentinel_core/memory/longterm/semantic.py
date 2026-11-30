"""意味の検索(埋め込み)と、意味の近い記憶をつなぐ線(記憶のグラフ 段階2)。"""

from __future__ import annotations

from collections.abc import Sequence

from sentinel_core.memory import graph
from sentinel_core.memory.longterm.base import StoreBase
from sentinel_core.memory.longterm.models import MemoryHit
from sentinel_core.memory.longterm.text import entity_text
from sentinel_core.memory.longterm.vectors import (
    _VEC_ROWS,
    cosine_distance,
    pack_vector,
    unpack_vector,
)
from sentinel_core.memory.store import now_iso


class SemanticMixin(StoreBase):
    """LongTermStore の一部。意味の検索(埋め込み)と、意味の近い記憶をつなぐ線。"""

    # --- 意味の検索(埋め込み) ---
    def missing_embeddings(self, model: str, limit: int = 64) -> list[tuple[str, str, str]]:
        """埋め込みがまだ無い(または別のモデルで作った)有効な記憶。(種類, ID, 文)の古い順。"""
        with self._tx() as c:
            rows = c.execute(
                "SELECT 'fact', f.id, f.content, f.rowid FROM facts f "
                "LEFT JOIN memory_embeddings e ON e.item_type='fact' AND e.item_id=f.id "
                "WHERE f.status='active' AND (e.item_id IS NULL OR e.model<>?) "
                "UNION ALL "
                "SELECT 'episode', ep.id, ep.summary, ep.rowid FROM episodes ep "
                "LEFT JOIN memory_embeddings e ON e.item_type='episode' AND e.item_id=ep.id "
                "WHERE ep.status='active' AND (e.item_id IS NULL OR e.model<>?) "
                "ORDER BY 4 LIMIT ?",
                (model, model, limit),
            ).fetchall()
            out = [(str(r[0]), str(r[1]), str(r[2])) for r in rows]
            # もの(人物・概念など。段階3)は、関係の推測で近い記憶を探すために埋め込む。
            # 名前だけだと短すぎるので、種類と別名も入れる(「人物: 田中さん(別名: 田中部長)」)
            if len(out) < limit:
                kinds = ",".join(f"'{k}'" for k in graph.ENTITY_KINDS)
                for r in c.execute(
                    "SELECT n.id, n.kind, n.label FROM mem_nodes n "
                    "LEFT JOIN memory_embeddings e ON e.item_type='entity' AND e.item_id=n.id "
                    f"WHERE n.kind IN ({kinds}) AND n.status='active' "
                    "AND (e.item_id IS NULL OR e.model<>?) ORDER BY n.created_at LIMIT ?",
                    (model, limit - len(out)),
                ).fetchall():
                    out.append(("entity", str(r[0]), entity_text(c, r[0], r[1], r[2])))
        return out

    def save_embedding(
        self, item_type: str, item_id: str, model: str, vec: Sequence[float]
    ) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT OR REPLACE INTO memory_embeddings"
                "(item_type,item_id,model,dim,embedding,created_at) VALUES(?,?,?,?,?,?)",
                (item_type, item_id, model, len(vec), pack_vector(vec), now_iso()),
            )

    def search_vector(
        self,
        vec: Sequence[float],
        model: str,
        character_id: str | None,
        *,
        limit: int = 10,
        max_distance: float = 2.0,
        episodes: bool = True,
        any_character: bool = False,
    ) -> list[MemoryHit]:
        """意味の近い記憶を、近い順に(score = コサイン距離)。max_distance より遠いものは捨てる。

        記憶が数千件までなら、全件と距離を測っても数ミリ秒で終わる(索引は作らない)。
        """
        params = {
            "model": model,
            "dim": len(vec),
            "character_id": character_id,
            "episodes": 1 if episodes else 0,
            "any_character": 1 if any_character else 0,
            "q": pack_vector(vec),
        }
        text = "COALESCE(f.content, ep.summary)"
        with self._vec_tx() as (c, ok):
            if ok:
                rows = [
                    (r[0], r[1], r[2], float(r[3]))
                    for r in c.execute(
                        f"SELECT e.item_type, e.item_id, {text}, "
                        f"vec_distance_cosine(e.embedding, :q) AS d {_VEC_ROWS} "
                        "ORDER BY d LIMIT :limit",
                        {**params, "limit": limit},
                    )
                ]
            else:
                rows = sorted(
                    (
                        (r[0], r[1], r[2], cosine_distance(vec, unpack_vector(r[3])))
                        for r in c.execute(
                            f"SELECT e.item_type, e.item_id, {text}, e.embedding {_VEC_ROWS}",
                            params,
                        )
                    ),
                    key=lambda x: x[3],
                )[:limit]
        return [MemoryHit(t, i, txt, d) for t, i, txt, d in rows if d <= max_distance]

    def merge_duplicate(self, new_id: str, old_id: str, distance: float | None = None) -> None:
        """意味がほぼ同じ事実の、新しい方を古い方へまとめる(言い換えの重複を消す)。

        新しい方は「置き換え済み」にして古い方を指す(行は消さない。画面から確かめられる)。
        古い方は「再確認した」ことになるので、更新日時と確かさを上げる。
        AI が自動でまとめたものなので、変更の記録を残し、記憶の窓から取り消せるようにする。
        """
        now = now_iso()
        why = "意味がほぼ同じ言い換えとしてまとめた"
        if distance is not None:
            why += f"(距離 {distance:.3f})"
        batch = graph.Batch("dedup", why)
        with self._tx() as c:
            new = c.execute(
                "SELECT confidence FROM facts WHERE id=? AND status='active'", (new_id,)
            ).fetchone()
            if new is None:
                return
            with graph.tracked(c, batch, "merge", "fact", new_id):
                c.execute(
                    "UPDATE facts SET status='superseded', superseded_by=?, updated_at=? "
                    "WHERE id=?",
                    (old_id, now, new_id),
                )
            with graph.tracked(c, batch, "reconfirm", "fact", old_id):
                c.execute(
                    "UPDATE facts SET confidence=MAX(confidence, ?), updated_at=? WHERE id=?",
                    (float(new[0]), now, old_id),
                )
            graph.add_edge(c, batch, old_id, new_id, "supersedes", rationale=why)

    # --- 意味の近い記憶をつなぐ(記憶のグラフ 段階2) ---
    def unlinked_embeddings(
        self, model: str, limit: int = 32
    ) -> list[tuple[str, str, list[float]]]:
        """埋め込みはあるが、まだ意味の近い記憶を探していない有効な記憶(種類, ID, 埋め込み)。"""
        with self._tx() as c:
            rows = c.execute(
                "SELECT e.item_type, e.item_id, e.embedding FROM memory_embeddings e "
                "JOIN mem_nodes n ON n.id=e.item_id "
                "WHERE e.model=? AND n.status='active' AND n.linked_model IS NOT ? "
                "AND n.kind IN ('fact','episode') "  # ものは意味の近さの線を張らない(推測で結ぶ)
                "ORDER BY n.created_at LIMIT ?",
                (model, model, limit),
            ).fetchall()
        return [(r[0], r[1], unpack_vector(r[2])) for r in rows]

    def link_similar(
        self,
        batch: graph.Batch,
        item_id: str,
        vec: Sequence[float],
        model: str,
        *,
        max_distance: float,
        max_links: int,
    ) -> int:
        """意味の近い記憶(キャラを問わない)と similar_to の線でつなぐ。足した線の数を返す。

        すでに何かの線(置き換え・出来事と事実など)でつながっている組は足さない。
        探し終えた印(mem_nodes.linked_model)を付け、同じ記憶を何度も探さないようにする。
        """
        hits = self.search_vector(
            vec, model, None, limit=max_links + 1, max_distance=max_distance, any_character=True
        )
        added = 0
        with self._tx() as c:
            for h in hits:
                if added >= max_links:
                    break
                if h.item_id == item_id or graph.has_edge(c, item_id, h.item_id):
                    continue
                graph.add_edge(
                    c,
                    batch,
                    item_id,
                    h.item_id,
                    "similar_to",
                    confidence=round(max(0.0, 1.0 - h.score), 3),
                    rationale=f"意味が近い(距離 {h.score:.3f})",
                )
                added += 1
            c.execute("UPDATE mem_nodes SET linked_model=? WHERE id=?", (model, item_id))
        return added
