"""知識の表(knowledge_docs / knowledge_chunks / knowledge_fts。DB の版26)の読み書き。"""

from __future__ import annotations

import hashlib
import sqlite3
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sentinel_core.db import new_id
from sentinel_core.db.store import now_iso
from sentinel_core.knowledge.reader import Chunk, Found
from sentinel_core.memory.longterm.base import StoreBase
from sentinel_core.memory.longterm.vectors import cosine_distance, pack_vector, unpack_vector

_HIT_COLUMNS = (
    "k.id, k.heading, k.text, d.id AS doc_id, d.title, d.root, d.path, d.mtime "
    "FROM knowledge_chunks k JOIN knowledge_docs d ON d.id=k.doc_id"
)


@dataclass(frozen=True)
class Hit:
    """探して見つけた塊1つ。"""

    id: str
    doc_id: str
    title: str
    heading: str
    text: str
    path: str  # 選んだフォルダからの相対の場所
    mtime: float
    distance: float | None  # 意味の距離(0 = 同じ意味)。埋め込みが無ければ None

    @property
    def label(self) -> str:
        """出典の書き方(「Python メモ › 仮想環境」)。"""
        return source_label(self.title, self.heading)


def source_label(title: str, heading: str) -> str:
    return f"{title} › {heading}" if heading else title


def index_text(title: str, heading: str, text: str) -> str:
    """索引と埋め込みに使う文。題名と見出しにしか出ない言葉でも見つかるように、前に付ける。"""
    return f"{source_label(title, heading)}\n{text}"


class KnowledgeStore(StoreBase):
    # --- 読み込み ---
    def known(self, root: Path) -> dict[str, dict[str, Any]]:
        """そのフォルダの、前に読んだファイル(相対の場所 → 行)。"""
        with self._tx() as c:
            rows = c.execute("SELECT * FROM knowledge_docs WHERE root=?", (str(root),)).fetchall()
        return {r["path"]: dict(r) for r in rows}

    def touch(self, doc_id: str, found: Found) -> None:
        """中身は同じで、日時だけ変わったファイル。"""
        with self._tx() as c:
            c.execute(
                "UPDATE knowledge_docs SET size=?, mtime=? WHERE id=?",
                (found.size, found.mtime, doc_id),
            )

    def save_doc(
        self,
        root: Path,
        path: str,
        found: Found,
        digest: str,
        chunks: Sequence[Chunk],
        error: str | None = None,
    ) -> None:
        """ファイル1つを入れ直す。中身の変わらない塊は残し、埋め込みを作り直さない。"""
        title = Path(path).stem
        with self._tx() as c:
            row = c.execute(
                "SELECT id FROM knowledge_docs WHERE root=? AND path=?", (str(root), path)
            ).fetchone()
            doc_id = row[0] if row else new_id()
            c.execute(
                "INSERT INTO knowledge_docs(id,root,path,title,hash,size,mtime,read_at,error) "
                "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET hash=excluded.hash, "
                "size=excluded.size, mtime=excluded.mtime, read_at=excluded.read_at, "
                "error=excluded.error",
                (
                    doc_id,
                    str(root),
                    path,
                    title,
                    digest,
                    found.size,
                    found.mtime,
                    now_iso(),
                    error,
                ),
            )
            old = {
                r[0] for r in c.execute("SELECT id FROM knowledge_chunks WHERE doc_id=?", (doc_id,))
            }
            seen: Counter[str] = Counter()
            keep: set[str] = set()
            for seq, chunk in enumerate(chunks):
                # ID は中身から決める。同じ中身なら読み直しても同じ ID になり、
                # 埋め込みも参照履歴のつながりも残る。同じ文が2つあれば番号で分ける
                body = f"{chunk.heading}\n{chunk.text}"
                seen[body] += 1
                cid = hashlib.sha256(f"{doc_id}\n{seen[body]}\n{body}".encode()).hexdigest()[:32]
                keep.add(cid)
                if cid in old:
                    c.execute("UPDATE knowledge_chunks SET seq=? WHERE id=?", (seq, cid))
                    continue
                c.execute(
                    "INSERT INTO knowledge_chunks(id,doc_id,seq,heading,text) VALUES(?,?,?,?,?)",
                    (cid, doc_id, seq, chunk.heading, chunk.text),
                )
                c.execute(
                    "INSERT INTO knowledge_fts(chunk_id,text) VALUES(?,?)",
                    (cid, index_text(title, chunk.heading, chunk.text)),
                )
            _delete_chunks(c, old - keep)

    def drop_docs(self, doc_ids: Sequence[str]) -> None:
        """無くなったファイル・外したフォルダの分を消す。"""
        with self._tx() as c:
            for doc_id in doc_ids:
                rows = c.execute("SELECT id FROM knowledge_chunks WHERE doc_id=?", (doc_id,))
                _delete_chunks(c, {r[0] for r in rows.fetchall()})
                c.execute("DELETE FROM knowledge_docs WHERE id=?", (doc_id,))

    def docs_outside(self, roots: Sequence[Path]) -> list[str]:
        """今選んでいるフォルダのものではない(フォルダを外した)ファイル。"""
        now = {str(r) for r in roots}
        with self._tx() as c:
            rows = c.execute("SELECT id, root FROM knowledge_docs").fetchall()
        return [r["id"] for r in rows if r["root"] not in now]

    # --- 埋め込み ---
    def without_embedding(self, model: str, limit: int) -> list[tuple[str, str]]:
        """埋め込みがまだ無い(または別のモデルで作った)塊。(ID, 埋め込みにする文)"""
        with self._tx() as c:
            rows = c.execute(
                "SELECT k.id, d.title, k.heading, k.text FROM knowledge_chunks k "
                "JOIN knowledge_docs d ON d.id=k.doc_id WHERE k.model IS NOT ? LIMIT ?",
                (model, limit),
            ).fetchall()
        return [(r[0], index_text(r[1], r[2], r[3])) for r in rows]

    def save_embeddings(
        self, model: str, ids: Sequence[str], vectors: Sequence[Sequence[float]]
    ) -> None:
        with self._tx() as c:
            c.executemany(
                "UPDATE knowledge_chunks SET embedding=?, model=?, dim=? WHERE id=?",
                [(pack_vector(v), model, len(v), cid) for cid, v in zip(ids, vectors, strict=True)],
            )

    # --- 探す ---
    def near(self, vec: Sequence[float], model: str, limit: int) -> list[Hit]:
        """意味の近い順。"""
        args = {"model": model, "dim": len(vec), "limit": limit, "q": pack_vector(vec)}
        where = "WHERE k.model=:model AND k.dim=:dim"
        with self._vec_tx() as (c, ok):
            if ok:
                rows = c.execute(
                    f"SELECT vec_distance_cosine(k.embedding, :q) AS distance, {_HIT_COLUMNS} "
                    f"{where} ORDER BY distance LIMIT :limit",
                    args,
                ).fetchall()
                return [_hit(r, float(r["distance"])) for r in rows]
            # 拡張が使えない環境では Python で測る。文まで全部読むと重いので、先に距離だけ
            scored = sorted(
                (cosine_distance(vec, unpack_vector(r[1])), r[0])
                for r in c.execute(
                    f"SELECT k.id, k.embedding FROM knowledge_chunks k {where}", args
                )
            )[:limit]
            return [
                _hit(c.execute(f"SELECT {_HIT_COLUMNS} WHERE k.id=?", (cid,)).fetchone(), d)
                for d, cid in scored
            ]

    def with_words(
        self, words: Sequence[str], limit: int, vec: Sequence[float] | None, model: str | None
    ) -> list[Hit]:
        """言葉のどれかが入っている塊。埋め込みがあれば距離も付ける。

        3文字以上は FTS5(trigram)、2文字は LIKE で探す(trigram は3文字未満を引けないため)。
        """
        ids: list[str] = []
        with self._tx() as c:
            long = [w for w in words if len(w) >= 3]
            if long:
                match = " OR ".join('"' + w.replace('"', '""') + '"' for w in long)
                ids += [
                    r[0]
                    for r in c.execute(
                        "SELECT chunk_id FROM knowledge_fts WHERE knowledge_fts MATCH ? "
                        "ORDER BY bm25(knowledge_fts) LIMIT ?",
                        (match, limit),
                    )
                ]
            for w in words:
                if len(w) == 2:
                    ids += [
                        r[0]
                        for r in c.execute(
                            "SELECT chunk_id FROM knowledge_fts WHERE text LIKE ? LIMIT ?",
                            (f"%{w}%", limit),
                        )
                    ]
            out: list[Hit] = []
            for cid in dict.fromkeys(ids):
                r = c.execute(
                    f"SELECT k.embedding, k.model, {_HIT_COLUMNS} WHERE k.id=?", (cid,)
                ).fetchone()
                if r is None:
                    continue
                far = None
                if vec is not None and r["embedding"] is not None and r["model"] == model:
                    far = cosine_distance(vec, unpack_vector(r["embedding"]))
                out.append(_hit(r, far))
        return out

    # --- 画面 ---
    def counts(self) -> dict[str, int]:
        with self._tx() as c:
            docs, failed = c.execute(
                "SELECT COUNT(*), COALESCE(SUM(error IS NOT NULL),0) FROM knowledge_docs"
            ).fetchone()
            chunks, embedded = c.execute(
                "SELECT COUNT(*), COUNT(embedding) FROM knowledge_chunks"
            ).fetchone()
        return {"docs": docs, "failed": failed, "chunks": chunks, "embedded": embedded}

    def list_docs(self) -> list[dict[str, Any]]:
        """読み込んだファイルの一覧。返事に渡した回数と、最後に渡した日時も付ける。"""
        with self._tx() as c:
            rows = c.execute(
                "SELECT d.id, d.root, d.path, d.title, d.mtime, d.read_at, d.error, "
                "(SELECT COUNT(*) FROM knowledge_chunks k WHERE k.doc_id=d.id) AS chunks, "
                "u.used, u.last_used FROM knowledge_docs d LEFT JOIN ("
                " SELECT k.doc_id, COUNT(DISTINCT t.id) AS used, MAX(t.started_at) AS last_used "
                " FROM recall_traces r JOIN knowledge_chunks k ON k.id=r.item_id "
                " JOIN turn_logs t ON t.id=r.turn_id WHERE r.item_type='knowledge' "
                " GROUP BY k.doc_id) u ON u.doc_id=d.id ORDER BY d.root, d.path"
            ).fetchall()
        return [{**dict(r), "used": r["used"] or 0} for r in rows]

    def doc(self, doc_id: str) -> dict[str, Any] | None:
        """ファイル1つの塊(文つき)と、その塊を渡した返事(新しい順に20件)。"""
        with self._tx() as c:
            row = c.execute(
                "SELECT id, root, path, title, mtime, read_at, error FROM knowledge_docs "
                "WHERE id=?",
                (doc_id,),
            ).fetchone()
            if row is None:
                return None
            chunks = c.execute(
                "SELECT id, heading, text FROM knowledge_chunks WHERE doc_id=? ORDER BY seq",
                (doc_id,),
            ).fetchall()
            turns = c.execute(
                "SELECT t.id, t.started_at, k.heading, substr(m.content,1,80) AS query "
                "FROM recall_traces r JOIN knowledge_chunks k ON k.id=r.item_id "
                "JOIN turn_logs t ON t.id=r.turn_id "
                "LEFT JOIN messages m ON m.id=t.query_message_id "
                "WHERE r.item_type='knowledge' AND k.doc_id=? ORDER BY t.rowid DESC LIMIT 20",
                (doc_id,),
            ).fetchall()
        return {
            **dict(row),
            "chunks": [dict(r) for r in chunks],
            "turns": [dict(r) for r in turns],
        }


def _delete_chunks(c: sqlite3.Connection, ids: set[str]) -> None:
    for cid in ids:
        c.execute("DELETE FROM knowledge_fts WHERE chunk_id=?", (cid,))
        c.execute("DELETE FROM knowledge_chunks WHERE id=?", (cid,))


def _hit(r: sqlite3.Row, distance: float | None) -> Hit:
    return Hit(
        id=r["id"],
        doc_id=r["doc_id"],
        title=r["title"],
        heading=r["heading"],
        text=r["text"],
        path=r["path"],
        mtime=r["mtime"],
        distance=distance,
    )
