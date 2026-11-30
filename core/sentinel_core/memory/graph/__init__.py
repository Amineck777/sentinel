"""記憶のグラフの係(記憶のグラフ化 設計書 v0.1 の段階1〜3)。

記憶は次の層に分かれる(設計書 §3)。
- 原本層: 会話の原文(messages)、出来事(episodes)、事実(facts)
- グラフ層: ノード(mem_nodes)とエッジ(mem_edges)。事実・出来事と同じ id のノードを作って結ぶ。
  人物・組織・場所・概念・目標(段階3。まとめて「もの」entity と呼ぶ)は、ノード表だけで表す
  (別名は mem_aliases)
- 履歴層: 変更の記録(mem_revisions)。取り消し(元に戻す)に使う

この係の決まり:
- 事実・出来事・エッジを書き換えるときは、必ずここの関数を通す。
  中身(facts / episodes)とノード(mem_nodes)を同じトランザクションでそろえ、変更の記録も残す
- 変更の記録は「変更前」と「変更後」の行をまるごと JSON で残す。1回の操作で変わったものは
  同じ batch_id にまとめ、まとめて取り消せる(マスターの操作も、AI の自動整理も)
- 取り消しは、変更の記録を消すのではなく「逆の変更」を新しく記録する(取り消しも履歴に残る)
- 完全に削除だけは取り消せない。中身(文)を残さないことが目的なので、履歴からも消す

ここの関数は sqlite3.Row を返す接続(row_factory = sqlite3.Row)を受け取る前提。

ファイルの分け方(外からは今までどおり `from sentinel_core.memory.graph import X` で使う):
- base.py: 表と列の決まり、エラー、ID、接続、Batch、小さな道具
- dates.py: 日付と時間(いつの話か、ローカルの日付、有効期間からの状態)
- revisions.py: 行の読み書きと変更の記録(低い層。tracked() を必ず通す)
- links.py: 線(エッジ)と「もの」の書き込み
- views.py / history.py / edits.py / proposals.py / purge.py: 記憶の窓の操作(高い層)。
  それぞれ MemoryGraph の一部(Mixin)で、この __init__.py で1つのクラスにまとめる
"""

from __future__ import annotations

from pathlib import Path

from sentinel_core.memory.graph.base import (
    EDITABLE,
    ENTITY_KINDS,
    ITEM_TYPES,
    ORIGINS,
    TABLES,
    TEXT_COLUMN,
    Batch,
    ConflictError,
    GraphError,
    NotFoundError,
    _json_list,
    aliases_of,
    connect,
    item_text,
    new_id,
)
from sentinel_core.memory.graph.dates import day_start, local_day, node_status, normalize_when
from sentinel_core.memory.graph.edits import EditsMixin
from sentinel_core.memory.graph.history import HistoryMixin
from sentinel_core.memory.graph.links import (
    add_edge,
    entity_index,
    has_edge,
    link_mentions,
    link_precedes,
    name_keys,
    upsert_entity,
)
from sentinel_core.memory.graph.proposals import ProposalsMixin
from sentinel_core.memory.graph.purge import PurgeMixin
from sentinel_core.memory.graph.revisions import (
    default_origin,
    index_text,
    record,
    snapshot,
    sync_node,
    tracked,
)
from sentinel_core.memory.graph.views import ViewsMixin

__all__ = [
    "Batch",
    "ConflictError",
    "EDITABLE",
    "ENTITY_KINDS",
    "GraphError",
    "ITEM_TYPES",
    "MemoryGraph",
    "NotFoundError",
    "ORIGINS",
    "TABLES",
    "TEXT_COLUMN",
    "add_edge",
    "aliases_of",
    "connect",
    "day_start",
    "default_origin",
    "entity_index",
    "has_edge",
    "index_text",
    "item_text",
    "link_mentions",
    "link_precedes",
    "local_day",
    "name_keys",
    "new_id",
    "node_status",
    "normalize_when",
    "record",
    "snapshot",
    "sync_node",
    "tracked",
    "upsert_entity",
]

# node_status と同じ決め方の SQL(突き合わせで使う)
_NODE_STATUS_F = (
    "(CASE WHEN f.archived_at IS NOT NULL AND f.status='active' THEN 'archived' ELSE f.status END)"
)


_NODE_STATUS_E = (
    "(CASE WHEN e.archived_at IS NOT NULL AND e.status='active' THEN 'archived' ELSE e.status END)"
)


class MemoryGraph(ViewsMixin, EditsMixin, ProposalsMixin, HistoryMixin, PurgeMixin):
    """記憶の窓(一覧・編集・忘れる・完全に削除・元に戻す)の操作。

    中身は Mixin ごとのファイルにある。ここには起動時の突き合わせと線の補完だけを置く。
    """

    def __init__(self, db_path: Path) -> None:
        # 表は Store(store.py)が起動時に版7まで作ってある前提。同じファイルを開く
        self._path = db_path

    # --- そろえる ---
    def reconcile(self) -> dict[str, int]:
        """事実・出来事とノードの食い違いを直す(起動時に呼ぶ「突き合わせ」)。

        書き込みはすべてこの係を通すので、ふだんは何も起きない。古い版のアプリで書いた、
        手で DB を直した、などで食い違ったときのための保険。直した件数を返す。
        """
        fixed = removed = 0
        with connect(self._path) as c:
            stale = c.execute(
                "SELECT 'fact' AS t, f.id FROM facts f LEFT JOIN mem_nodes n ON n.id=f.id "
                "WHERE n.id IS NULL OR n.label IS NOT f.content "
                f"  OR n.status IS NOT {_NODE_STATUS_F} "
                "  OR n.importance IS NOT f.importance OR n.confidence IS NOT f.confidence "
                "UNION ALL "
                "SELECT 'episode', e.id FROM episodes e LEFT JOIN mem_nodes n ON n.id=e.id "
                "WHERE n.id IS NULL OR n.label IS NOT e.summary "
                f"  OR n.status IS NOT {_NODE_STATUS_E} "
                "  OR n.importance IS NOT e.importance"
            ).fetchall()
            for r in stale:
                sync_node(c, r[0], r[1])
                fixed += 1
            removed = c.execute(
                "DELETE FROM mem_nodes WHERE kind IN ('fact','episode') AND id NOT IN "
                "(SELECT id FROM facts UNION ALL SELECT id FROM episodes)"
            ).rowcount
        return {"fixed": fixed, "removed": removed}

    def backfill_links(self) -> int:
        """段階2より前に作った記憶にも、LLM を使わない線(時間の順・出来事と事実)を張る。

        起動時に呼ぶ。張るものが無ければ何もしない(何度呼んでも同じ結果)。足した線の数を返す。
        """
        batch = Batch("system", "前からある記憶に、時間の順と出来事・事実の線を張った")
        added = 0
        with connect(self._path) as c:
            for r in c.execute("SELECT id FROM episodes ORDER BY ended_at, rowid").fetchall():
                added += link_precedes(c, batch, r["id"])
            # 発言 ID → それを元にした出来事(出来事は会話のまとまり全体を出典に持つ)
            by_message: dict[str, str] = {}
            for r in c.execute("SELECT id, source_message_ids FROM episodes"):
                for m in _json_list(r["source_message_ids"]):
                    by_message.setdefault(m, r["id"])
            rows = c.execute(
                "SELECT f.id, f.source_message_ids FROM facts f WHERE NOT EXISTS "
                "(SELECT 1 FROM mem_edges e WHERE e.dst=f.id AND e.type='mentions')"
            ).fetchall()
            for r in rows:
                episode = next(
                    (by_message[m] for m in _json_list(r["source_message_ids"]) if m in by_message),
                    None,
                )
                if episode is not None:
                    added += link_mentions(c, batch, episode, r["id"])
        return added
