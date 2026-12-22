"""キーワード検索(3文字の窓で FTS を引く)。"""

from __future__ import annotations

import sqlite3

from sentinel_core.memory.longterm.base import StoreBase
from sentinel_core.memory.longterm.models import MemoryHit
from sentinel_core.memory.longterm.text import query_terms, topic_terms


class KeywordsMixin(StoreBase):
    """LongTermStore の一部。キーワード検索(3文字の窓で FTS を引く)。"""

    # --- キーワード検索 ---
    def search_keyword(
        self, query: str, character_id: str | None, limit: int = 10, topic_only: bool = False
    ) -> list[MemoryHit]:
        """キーワードで記憶を探す(ADR 0116 論点3 の片方。意味の検索は PR3)。

        - 事実は全キャラ共有、出来事は character_id のキャラのものだけ(論点5)
        - 3文字以上のかたまりは FTS5(trigram)で、2文字のかたまりは LIKE で探す
          (trigram は3文字未満の語を引けないため。「仕事」「映画」など)
        - topic_only なら「今日は」「しよう」のような、どの話にも出る言葉では探さない
        """
        trigrams, short_words = topic_terms(query) if topic_only else query_terms(query)
        hits: dict[tuple[str, str], MemoryHit] = {}
        with self._tx() as c:
            if trigrams:
                # 各3文字を OR でつなぐ。多く一致した記憶ほど bm25 の値が小さく(良く)なる
                match = " OR ".join('"' + t.replace('"', '""') + '"' for t in trigrams)
                rows = c.execute(
                    "SELECT item_type, item_id, text, bm25(memory_fts) AS score FROM memory_fts "
                    "WHERE memory_fts MATCH ? ORDER BY score LIMIT ?",
                    (match, limit * 4),  # 下で無効な記憶を外すので多めに取る
                ).fetchall()
                for r in rows:
                    hits.setdefault((r[0], r[1]), MemoryHit(r[0], r[1], r[2], float(r[3])))
            for word in short_words:
                like = f"%{word}%"
                for r in c.execute(
                    "SELECT item_type, item_id, text FROM memory_fts WHERE text LIKE ? LIMIT ?",
                    (like, limit * 4),
                ).fetchall():
                    # LIKE の一致は順位を付けられないので、FTS の一致より少し後ろに置く
                    hits.setdefault((r[0], r[1]), MemoryHit(r[0], r[1], r[2], 0.0))
            visible = self._visible_ids(c, character_id, list(hits))
        ranked = sorted((h for k, h in hits.items() if k in visible), key=lambda h: h.score)
        return ranked[:limit]

    @staticmethod
    def _visible_ids(
        c: sqlite3.Connection, character_id: str | None, keys: list[tuple[str, str]]
    ) -> set[tuple[str, str]]:
        """検索で見つかったもののうち、今のキャラが思い出してよい有効な記憶。"""
        out: set[tuple[str, str]] = set()
        for item_type, item_id in keys:
            if item_type == "fact":
                row = c.execute(
                    "SELECT 1 FROM facts WHERE id=? AND status='active'", (item_id,)
                ).fetchone()
            else:
                row = c.execute(
                    "SELECT 1 FROM episodes WHERE id=? AND status='active' AND character_id IS ?",
                    (item_id, character_id),
                ).fetchone()
            if row:
                out.add((item_type, item_id))
        return out
