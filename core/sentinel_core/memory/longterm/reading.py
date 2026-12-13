"""読む: 事実・出来事の一覧、プロンプト用の事実、関係をたどる(記憶のグラフ 段階4)。"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Any

from sentinel_core.memory import graph
from sentinel_core.memory.longterm.base import StoreBase
from sentinel_core.memory.longterm.models import Link


class ReadingMixin(StoreBase):
    """LongTermStore の一部。読む(一覧・プロンプト用の事実・関係をたどる)。"""

    # --- 読む ---
    def active_facts(self, limit: int = 40) -> list[dict[str, Any]]:
        """マスターについての有効な事実を、固定枠 → 重要度 → 新しい順で。

        記憶づくりに「すでに覚えていること」として渡す(重複と訂正を見分けさせるため)。
        キャラ自身の事実(subject=self)は入れない(固定枠にも入れない。話題が合ったときだけ)。
        """
        with self._tx() as c:
            rows = c.execute(
                "SELECT * FROM facts WHERE status='active' AND subject='master' "
                "ORDER BY pinned DESC, importance DESC, updated_at DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def plan_facts(self, first_day: str, last_day: str) -> list[dict[str, Any]]:
        """期限(expires_at = その日)が first_day〜last_day の、マスターの予定・約束。

        エヴァから話しかける機能(ADR 0124)が「お忘れなく」「いかがでしたか」に使う。

        日付は YYYY-MM-DD。忘れた・しまった記憶は入れない。
        """
        with self._tx() as c:
            rows = c.execute(
                "SELECT id, category, content, expires_at FROM facts WHERE status='active' "
                "AND subject='master' AND category IN ('plan','promise') AND archived_at IS NULL "
                "AND substr(expires_at,1,10) BETWEEN ? AND ? ORDER BY expires_at, importance DESC",
                (first_day, last_day),
            ).fetchall()
        return [dict(r) for r in rows]

    def known_entity_names(self, limit: int = 40) -> list[str]:
        """記憶づくりに見せる「すでに知っているもの」の名前(よく出る順)。忘れたものは見せない。"""
        kinds = ",".join(f"'{k}'" for k in graph.ENTITY_KINDS)
        with self._tx() as c:
            rows = c.execute(
                f"SELECT label FROM mem_nodes WHERE kind IN ({kinds}) AND status='active' "
                "ORDER BY importance DESC, updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [str(r[0]) for r in rows]

    def list_facts(self, include_inactive: bool = False) -> list[dict[str, Any]]:
        """画面・確認用の一覧(新しい順)。"""
        where = "" if include_inactive else "WHERE status='active'"
        with self._tx() as c:
            rows = c.execute(f"SELECT * FROM facts {where} ORDER BY rowid DESC").fetchall()
        return [dict(r) for r in rows]

    def list_episodes(
        self, character_id: str | None = None, any_character: bool = True
    ) -> list[dict[str, Any]]:
        """画面・確認用の一覧(新しい順)。any_character=False ならそのキャラの分だけ。"""
        with self._tx() as c:
            if any_character:
                rows = c.execute(
                    "SELECT * FROM episodes WHERE status='active' "
                    "ORDER BY ended_at DESC, rowid DESC"
                ).fetchall()
            else:
                rows = c.execute(
                    "SELECT * FROM episodes WHERE status='active' AND character_id IS ? "
                    "ORDER BY ended_at DESC, rowid DESC",
                    (character_id,),
                ).fetchall()
        return [dict(r) for r in rows]

    def get_items(self, keys: Sequence[tuple[str, str]]) -> dict[tuple[str, str], dict[str, Any]]:
        """(種類, ID) の一覧から、出来事・事実・ものの行を読む(思い出すときの並べ替え・表示用)。"""
        out: dict[tuple[str, str], dict[str, Any]] = {}
        tables = {"fact": "facts", "episode": "episodes", "entity": "mem_nodes"}
        with self._tx() as c:
            for item_type, item_id in keys:
                # entity(人物・目標など)は、関係をたどって思い出したときだけ来る(段階4)
                table = tables[item_type]
                row = c.execute(f"SELECT * FROM {table} WHERE id=?", (item_id,)).fetchone()
                if row is not None:
                    out[(item_type, item_id)] = dict(row)
        return out

    def previous_changes(self, fact_ids: Collection[str]) -> dict[str, str]:
        """事実ごとの「状況が変わる前」の文(段階6)。{今の事実の ID: 1つ前の版の文}。

        間違いだった古い版(valid_to が無い)は入れない。昔の誤りを思い出させないため。
        """
        out: dict[str, str] = {}
        ids = list(fact_ids)
        if not ids:
            return out
        marks = ",".join("?" * len(ids))
        with self._tx() as c:
            for r in c.execute(
                f"SELECT superseded_by, content FROM facts WHERE superseded_by IN ({marks}) "
                "AND status='superseded' AND valid_to IS NOT NULL ORDER BY valid_to, rowid",
                ids,
            ):
                out[r["superseded_by"]] = r["content"]  # 後ろ(いちばん新しい前の版)が残る
        return out

    def recent_episodes(self, character_id: str | None, limit: int) -> list[dict[str, Any]]:
        """そのキャラとの最近の出来事(新しい順)。挨拶など、探す言葉が無いときに使う。"""
        with self._tx() as c:
            rows = c.execute(
                "SELECT * FROM episodes WHERE status='active' AND character_id IS ? "
                "ORDER BY ended_at DESC, rowid DESC LIMIT ?",
                (character_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # --- 関係をたどる(記憶のグラフ 段階4) ---
    def links(self, node_ids: Collection[str]) -> dict[str, list[Link]]:
        """記憶ごとの、使っている線と、その先の使っている記憶(向きは問わない)。

        却下した線・忘れた記憶・古い版は入れない(思い出すときに通らない)。
        """
        out: dict[str, list[Link]] = {i: [] for i in node_ids}
        if not out:
            return out
        marks = ",".join("?" * len(out))
        ids = list(out)
        with self._tx() as c:
            rows = c.execute(
                "SELECT e.id, e.src, e.dst, e.type, e.origin, e.confidence, "
                "n.id AS other, n.kind, n.character_id FROM mem_edges e "
                "JOIN mem_nodes n ON n.id = CASE WHEN e.src IN "
                f"({marks}) THEN e.dst ELSE e.src END "
                f"WHERE (e.src IN ({marks}) OR e.dst IN ({marks})) "
                "AND e.status='active' AND n.status='active'",
                ids * 3,
            ).fetchall()
        for r in rows:
            # 両端とも node_ids に入っている線は、両方の記憶から見えるようにする
            for me in {r["src"], r["dst"]} & out.keys():
                other = r["dst"] if me == r["src"] else r["src"]
                kind = r["kind"] if other == r["other"] else self._kind_of(other)
                if kind is None:
                    continue
                out[me].append(
                    Link(
                        edge_id=r["id"],
                        type=r["type"],
                        origin=r["origin"],
                        confidence=float(r["confidence"]),
                        other_id=other,
                        other_kind=kind,
                        other_character_id=r["character_id"] if other == r["other"] else None,
                    )
                )
        return out

    def _kind_of(self, node_id: str) -> str | None:
        with self._tx() as c:
            row = c.execute(
                "SELECT kind FROM mem_nodes WHERE id=? AND status='active'", (node_id,)
            ).fetchone()
        return None if row is None else str(row[0])

    def is_confirmed(self, fact_id: str) -> bool:
        """マスターが画面で確かめた・直した事実か(自動のまとめの対象にしないため)。"""
        with self._tx() as c:
            row = c.execute("SELECT origin FROM mem_nodes WHERE id=?", (fact_id,)).fetchone()
        return bool(row) and row[0] == "confirmed"
