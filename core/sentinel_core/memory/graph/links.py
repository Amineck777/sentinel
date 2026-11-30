"""線(エッジ)と「もの」(人物・組織・場所・概念・目標。段階3)の書き込み。"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Sequence

from sentinel_core.memory.graph.base import _ENTITY_IN, Batch, aliases_of, new_id
from sentinel_core.memory.graph.revisions import tracked
from sentinel_core.memory.store import now_iso


def add_edge(
    c: sqlite3.Connection,
    batch: Batch,
    src: str,
    dst: str,
    edge_type: str,
    *,
    origin: str = "extracted",
    confidence: float = 1.0,
    rationale: str | None = None,
    evidence: Sequence[str] = (),
) -> str:
    """関係(エッジ)を足す。向きは src → dst(supersedes なら「新しい版 → 古い版」)。"""
    eid = new_id()
    now = now_iso()
    with tracked(c, batch, "link", "edge", eid):
        c.execute(
            "INSERT INTO mem_edges(id,src,dst,type,confidence,origin,evidence,rationale,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                eid,
                src,
                dst,
                edge_type,
                confidence,
                origin,
                json.dumps(list(evidence)),
                rationale,
                now,
                now,
            ),
        )
    return eid


def has_edge(c: sqlite3.Connection, a: str, b: str, edge_type: str | None = None) -> bool:
    """a と b の間に線があるか(向きは問わない)。edge_type を省くと種類も問わない。"""
    row = c.execute(
        "SELECT 1 FROM mem_edges WHERE ((src=:a AND dst=:b) OR (src=:b AND dst=:a)) "
        "AND (:t IS NULL OR type=:t) LIMIT 1",
        {"a": a, "b": b, "t": edge_type},
    ).fetchone()
    return row is not None


def link_precedes(c: sqlite3.Connection, batch: Batch, episode_id: str) -> bool:
    """同じキャラとの、直前の出来事 → この出来事 に「時間の順」(precedes)の線を張る。

    出来事を時間の鎖でつなぐと、グラフで「その前に何があったか」をたどれる。足したら True。
    """
    row = c.execute(
        "SELECT character_id, ended_at, rowid FROM episodes WHERE id=?", (episode_id,)
    ).fetchone()
    if row is None:
        return False
    prev = c.execute(
        "SELECT id FROM episodes WHERE character_id IS ? AND id<>? "
        "AND (ended_at < ? OR (ended_at = ? AND rowid < ?)) "
        "ORDER BY ended_at DESC, rowid DESC LIMIT 1",
        (row["character_id"], episode_id, row["ended_at"], row["ended_at"], row["rowid"]),
    ).fetchone()
    if prev is None or has_edge(c, prev["id"], episode_id, "precedes"):
        return False
    add_edge(c, batch, prev["id"], episode_id, "precedes", rationale="時間の順")
    return True


def link_mentions(
    c: sqlite3.Connection,
    batch: Batch,
    src: str,
    dst: str,
    rationale: str = "同じ会話で出てきた",
) -> bool:
    """src → dst に「触れる」(mentions)の線を張る。足したら True。

    - 出来事 → 事実: 事実は、どの会話(出来事)で出てきたかで出来事とつながる
    - 出来事 → もの: その会話に出てきた人物・概念など(段階3)
    - 事実 → もの: 事実がその人物・概念などについて述べている(段階3)
    """
    if src == dst or has_edge(c, src, dst, "mentions"):
        return False
    add_edge(c, batch, src, dst, "mentions", rationale=rationale)
    return True


# 人の名前の後ろに付く敬称。「田中さん」と「田中」を同じ人と見るために外す(人物のときだけ)
_HONORIFICS = ("さん", "くん", "君", "ちゃん", "様", "さま", "氏", "殿", "先輩")


_SPACES = re.compile(r"\s+")


def name_keys(name: str, kind: str) -> set[str]:
    """名前を比べるための形(名寄せの鍵)。全角半角・大文字小文字・空白の違いを無くす。

    人物は敬称も外した形も足す(「田中さん」「田中」→ どちらも「田中」を含む)。
    """
    raw = _SPACES.sub("", unicodedata.normalize("NFKC", name)).lower()
    keys = {raw} if raw else set()
    if kind == "person":
        for h in _HONORIFICS:
            if raw.endswith(h) and len(raw) > len(h):
                keys.add(raw[: -len(h)])
                break
    return keys


def entity_index(c: sqlite3.Connection) -> dict[str, str]:
    """名寄せの索引: 名前の鍵 → もののノード ID。名前と別名の両方から作る。

    「忘れた」ものも入れる(マスターが忘れさせたものを、同じ名前で作り直さないように)。
    """
    index: dict[str, str] = {}
    rows = c.execute(f"SELECT id, kind, label FROM mem_nodes WHERE kind IN ({_ENTITY_IN})")
    for r in rows.fetchall():
        names = [r["label"], *aliases_of(c, r["id"])]
        for n in names:
            for k in name_keys(n, r["kind"]):
                index.setdefault(k, r["id"])
    return index


def upsert_entity(
    c: sqlite3.Connection,
    batch: Batch,
    kind: str,
    name: str,
    aliases: Sequence[str],
    index: dict[str, str],
) -> tuple[str, bool]:
    """ものを1つ、名寄せしてから足す。(ノード ID, 新しく作ったか) を返す。

    名前か別名の鍵が索引にあれば同じものとみなし、新しい呼び方を別名に足し、重要度を少し上げる
    (何度も話に出るものほど大きく描かれる)。無ければ新しいノードを作る。
    名寄せを間違えると別人が混ざるので、鍵が一致したときだけまとめる(似ているだけではまとめない)。
    index は呼び出し側が entity_index で作り、ここで新しい名前を書き足す。
    """
    names = [name, *aliases]
    found = next(
        (index[k] for n in names for k in name_keys(n, kind) if k in index),
        None,
    )
    now = now_iso()
    if found is not None:
        row = c.execute("SELECT kind, label FROM mem_nodes WHERE id=?", (found,)).fetchone()
        known = {
            k for n in [row["label"], *aliases_of(c, found)] for k in name_keys(n, row["kind"])
        }
        new_aliases = [n for n in dict.fromkeys(names) if not (name_keys(n, row["kind"]) & known)]
        with tracked(c, batch, "reconfirm", "entity", found):
            c.execute(
                "UPDATE mem_nodes SET importance=MIN(0.9, importance + 0.05), updated_at=? "
                "WHERE id=?",
                (now, found),
            )
            for a in new_aliases:
                c.execute(
                    "INSERT OR IGNORE INTO mem_aliases(node_id,alias,created_at) VALUES(?,?,?)",
                    (found, a, now),
                )
        if new_aliases:  # 埋め込みの文(名前と別名)が変わったので作り直す
            c.execute("DELETE FROM memory_embeddings WHERE item_id=?", (found,))
        node_id, created = found, False
        node_kind = row["kind"]
    else:
        node_id, created, node_kind = new_id(), True, kind
        with tracked(c, batch, "create", "entity", node_id):
            c.execute(
                "INSERT INTO mem_nodes(id,kind,label,origin,confidence,importance,status,"
                "created_at,updated_at) VALUES(?,?,?,'extracted',0.8,0.4,'active',?,?)",
                (node_id, kind, name, now, now),
            )
            for a in dict.fromkeys(aliases):
                if name_keys(a, kind) - name_keys(name, kind):
                    c.execute(
                        "INSERT OR IGNORE INTO mem_aliases(node_id,alias,created_at) VALUES(?,?,?)",
                        (node_id, a, now),
                    )
    for n in names:
        for k in name_keys(n, node_kind):
            index.setdefault(k, node_id)
    return node_id, created
