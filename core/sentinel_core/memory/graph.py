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
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
import uuid
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sentinel_core.memory.store import now_iso

# 変更を記録する対象と、その表。entity(人物・組織・場所・概念・目標)はノード表そのもの
TABLES = {"fact": "facts", "episode": "episodes", "entity": "mem_nodes", "edge": "mem_edges"}
# 事実・出来事の「文」の列(キーワード検索の索引と埋め込みは、この文から作る)
TEXT_COLUMN = {"fact": "content", "episode": "summary"}
# 記憶の窓で一覧・詳細・操作ができる種類
ITEM_TYPES = ("fact", "episode", "entity")
# entity の種類(ノードの kind)。人物・組織(会社・学校)・場所・概念(技術・分野・趣味)・目標
ENTITY_KINDS = ("person", "org", "place", "concept", "goal")
ORIGINS = ("stated", "extracted", "inferred", "confirmed")
# 画面で直せる列
EDITABLE = {
    "fact": {"content", "category", "importance", "expires_at", "pinned", "valid_from"},
    "episode": {"summary", "importance"},
    "entity": {"label", "kind", "aliases", "importance"},
}

# 取り消すときに「後から別の変更が入っていないか」を見る列(作ったものを取り消すとき)。
# 確かさ(confidence)や更新日時は、記憶づくりが「再確認した」ときにも変わるので見ない
_KEY_FIELDS = (
    "content",
    "summary",
    "label",
    "aliases",
    "status",
    "pinned",
    "superseded_by",
    "src",
    "dst",
    "type",
)
# 変更前後の比べ方で無視する列(変更のたびに必ず変わるため)
_SKIP_FIELDS = {"updated_at"}

# 中身を画面に出すときの長さの上限(変更の一覧で、長い出来事を短くする)
_PREVIEW_CHARS = 60


class GraphError(Exception):
    """記憶の操作ができなかった(画面にそのまま見せる文を持つ)。"""


class NotFoundError(GraphError):
    pass


class ConflictError(GraphError):
    """取り消そうとした変更のあとに、同じところへ別の変更が入っている。"""


def new_id() -> str:
    return uuid.uuid4().hex


@dataclass
class Batch:
    """1回の操作(まとめて取り消せる単位)。

    actor は誰の変更か: master(マスターが画面で)/ extractor(記憶づくり)/
    dedup(意味が同じ事実のまとめ)/ system(移行・突き合わせ)。
    """

    actor: str
    reason: str | None = None
    id: str = field(default_factory=new_id)


@contextmanager
def connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    """接続を開き、ブロックの終わりで commit(例外なら rollback)して閉じる。"""
    with closing(sqlite3.connect(db_path)) as c, c:
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        yield c


# --- 行の読み書き(低い層) ---
def default_origin(item_type: str, row: dict[str, Any]) -> str:
    """新しいノードの確かさの区別。推測の事実は inferred、ほかは LLM が取り出したもの。"""
    if item_type == "fact" and row.get("kind") == "inference":
        return "inferred"
    return "extracted"


def snapshot(c: sqlite3.Connection, item_type: str, item_id: str) -> dict[str, Any] | None:
    """今の行をまるごと dict で(無ければ None)。事実・出来事にはノードの origin も足す。

    entity は別名(aliases)も一緒に入れる(別名の追加も、取り消せる変更にするため)。
    """
    if item_type == "entity":
        row = c.execute(
            f"SELECT * FROM mem_nodes WHERE id=? AND kind IN ({_ENTITY_IN})", (item_id,)
        ).fetchone()
        if row is None:
            return None
        snap = dict(row)
        snap["aliases"] = aliases_of(c, item_id)
        return snap
    row = c.execute(f"SELECT * FROM {TABLES[item_type]} WHERE id=?", (item_id,)).fetchone()
    if row is None:
        return None
    snap = dict(row)
    if item_type in TEXT_COLUMN:
        node = c.execute("SELECT origin FROM mem_nodes WHERE id=?", (item_id,)).fetchone()
        snap["origin"] = node["origin"] if node else default_origin(item_type, snap)
    return snap


def sync_node(
    c: sqlite3.Connection, item_type: str, item_id: str, origin: str | None = None
) -> None:
    """事実・出来事の行に合わせて、ノードの行を作る/直す/消す。

    origin を渡せばそれにする(マスターが確かめた = confirmed など)。渡さなければ今の値のまま
    (ノードがまだ無ければ default_origin)。
    """
    row = c.execute(f"SELECT * FROM {TABLES[item_type]} WHERE id=?", (item_id,)).fetchone()
    if row is None:
        c.execute("DELETE FROM mem_nodes WHERE id=?", (item_id,))
        return
    r = dict(row)
    if origin is None:
        node = c.execute("SELECT origin FROM mem_nodes WHERE id=?", (item_id,)).fetchone()
        origin = node["origin"] if node else default_origin(item_type, r)
    status = node_status(r)
    if item_type == "fact":
        values = (
            item_id,
            "fact",
            r["content"],
            origin,
            r["confidence"],
            r["importance"],
            status,
            r["source_character_id"],
            r.get("valid_from"),  # いつから正しいか(段階6。分からなければ空)
            # いつまで正しかったか(状況が変わった古い版)。無ければ予定・約束の期限
            r.get("valid_to") or r["expires_at"],
            r["created_at"],
            r["updated_at"],
        )
    else:
        values = (
            item_id,
            "episode",
            r["summary"],
            origin,
            1.0,  # 出来事は「あったこと」そのもの。確かさは事実ほど揺れない
            r["importance"],
            status,
            r["character_id"],
            r["started_at"],  # 出来事の有効期間 = 会話の始まりから終わり
            r["ended_at"],
            r["created_at"],
            now_iso(),
        )
    c.execute(
        "INSERT INTO mem_nodes(id,kind,label,origin,confidence,importance,status,character_id,"
        "valid_from,valid_to,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET label=excluded.label, origin=excluded.origin, "
        "confidence=excluded.confidence, importance=excluded.importance, "
        "status=excluded.status, character_id=excluded.character_id, "
        "valid_from=excluded.valid_from, valid_to=excluded.valid_to, "
        "updated_at=excluded.updated_at",
        values,
    )


_WHEN = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")


def normalize_when(value: Any, today: date | None = None) -> str | None:
    """「いつから」の日付を "YYYY" / "YYYY-MM" / "YYYY-MM-DD" にそろえる(段階6)。

    会話では「2020年から」「先月から」のように細かさがまちまちなので、分かる細かさのまま残す。
    形が違う・ありえない日付・未来の日付(today より後)は None(使わない)。
    """
    if not isinstance(value, str):
        return None
    m = _WHEN.match(value.strip())
    if not m:
        return None
    y, mo, d = m.group(1), m.group(2), m.group(3)
    try:
        first = date(int(y), int(mo or 1), int(d or 1))  # 月・日が正しいかもここで見る
    except ValueError:
        return None
    if first.year < 1900 or (today is not None and first > today):
        return None
    return value.strip()


def local_day(stamp: str | None) -> str:
    """DB の UTC 時刻("…Z")を、利用者の PC の日付("YYYY-MM-DD")にする。読めなければ今日。"""
    try:
        t = datetime.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return datetime.now().astimezone().date().isoformat()
    return t.astimezone().date().isoformat()


def node_status(row: dict[str, Any]) -> str:
    """事実・出来事の行から、ノードの status を決める。

    しまった記憶(archived_at あり)は、行の status は active のまま(話題が合えば検索で
    思い出す)で、ノードだけ archived にする(固定枠・関係をたどる思い出し・グラフから外す)。
    """
    if row.get("archived_at") and row.get("status") == "active":
        return "archived"
    return str(row.get("status"))


def index_text(c: sqlite3.Connection, item_type: str, item_id: str, text: str | None) -> None:
    """キーワード検索の索引を、今の文に合わせる(文が変われば埋め込みも作り直しにする)。"""
    c.execute("DELETE FROM memory_fts WHERE item_id=?", (item_id,))
    c.execute("DELETE FROM memory_embeddings WHERE item_id=?", (item_id,))
    if text:
        c.execute(
            "INSERT INTO memory_fts(text,item_type,item_id) VALUES(?,?,?)",
            (text, item_type, item_id),
        )


def record(
    c: sqlite3.Connection,
    batch: Batch,
    action: str,
    item_type: str,
    item_id: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    c.execute(
        "INSERT INTO mem_revisions(id,batch_id,actor,action,item_type,item_id,before_json,"
        "after_json,reason,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            new_id(),
            batch.id,
            batch.actor,
            action,
            item_type,
            item_id,
            None if before is None else json.dumps(before, ensure_ascii=False),
            None if after is None else json.dumps(after, ensure_ascii=False),
            batch.reason,
            now_iso(),
        ),
    )


@contextmanager
def tracked(
    c: sqlite3.Connection,
    batch: Batch,
    action: str,
    item_type: str,
    item_id: str,
    *,
    origin: str | None = None,
) -> Iterator[None]:
    """この中で行を書き換えると、ノードをそろえ、変更前後を記録する。

    使い方: `with tracked(c, batch, "edit", "fact", fid): c.execute("UPDATE facts ...")`
    """
    before = snapshot(c, item_type, item_id)
    yield
    if item_type in TEXT_COLUMN:
        sync_node(c, item_type, item_id, origin)
    after = snapshot(c, item_type, item_id)
    if _differs(before, after):
        record(c, batch, action, item_type, item_id, before, after)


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


# --- もの(人物・組織・場所・概念・目標。段階3) ---
_ENTITY_IN = ",".join(f"'{k}'" for k in ENTITY_KINDS)
# node_status と同じ決め方の SQL(突き合わせで使う)
_NODE_STATUS_F = (
    "(CASE WHEN f.archived_at IS NOT NULL AND f.status='active' THEN 'archived' ELSE f.status END)"
)
_NODE_STATUS_E = (
    "(CASE WHEN e.archived_at IS NOT NULL AND e.status='active' THEN 'archived' ELSE e.status END)"
)
# 人の名前の後ろに付く敬称。「田中さん」と「田中」を同じ人と見るために外す(人物のときだけ)
_HONORIFICS = ("さん", "くん", "君", "ちゃん", "様", "さま", "氏", "殿", "先輩")
_SPACES = re.compile(r"\s+")


def aliases_of(c: sqlite3.Connection, node_id: str) -> list[str]:
    return [
        r[0]
        for r in c.execute(
            "SELECT alias FROM mem_aliases WHERE node_id=? ORDER BY alias", (node_id,)
        )
    ]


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


def _differs(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    if a is None or b is None:
        return a is not b
    keys = (set(a) | set(b)) - _SKIP_FIELDS
    return any(a.get(k) != b.get(k) for k in keys)


def _write_row(
    c: sqlite3.Connection, item_type: str, item_id: str, state: dict[str, Any] | None
) -> None:
    """行を state の通りにする(None なら消す)。索引とノードもそろえる。"""
    table = TABLES[item_type]
    if item_type == "entity":
        # 別名は行の外(mem_aliases)にあるので、行と一緒に state の通りにそろえる
        c.execute("DELETE FROM mem_aliases WHERE node_id=?", (item_id,))
        for a in [] if state is None else state.get("aliases") or []:
            c.execute(
                "INSERT OR IGNORE INTO mem_aliases(node_id,alias,created_at) VALUES(?,?,?)",
                (item_id, a, now_iso()),
            )
    if state is None:
        c.execute(f"DELETE FROM {table} WHERE id=?", (item_id,))
    else:
        cols = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
        values = {k: state.get(k) for k in cols if k != "id"}
        if "updated_at" in values:
            values["updated_at"] = now_iso()  # 取り消しも1つの変更
        exists = c.execute(f"SELECT 1 FROM {table} WHERE id=?", (item_id,)).fetchone()
        if exists:
            sets = ", ".join(f"{k}=:{k}" for k in values)
            c.execute(f"UPDATE {table} SET {sets} WHERE id=:id", {**values, "id": item_id})
        else:
            names = ", ".join(["id", *values])
            marks = ", ".join(f":{k}" for k in ["id", *values])
            c.execute(f"INSERT INTO {table}({names}) VALUES({marks})", {**values, "id": item_id})
    if item_type in TEXT_COLUMN:
        text = None if state is None else state.get(TEXT_COLUMN[item_type])
        current = c.execute(
            "SELECT text FROM memory_fts WHERE item_id=? LIMIT 1", (item_id,)
        ).fetchone()
        if (current["text"] if current else None) != text:
            index_text(c, item_type, item_id, text)
        sync_node(c, item_type, item_id, None if state is None else state.get("origin"))


def _revert(c: sqlite3.Connection, batch: Batch, rev: sqlite3.Row) -> None:
    """変更の記録1件を取り消す(逆の変更を batch として記録する)。

    後から別の変更が入った列は、その変更を消さないように残す。
    取り消そうとした列そのものが後から変わっていたら ConflictError。
    """
    item_type, item_id = rev["item_type"], rev["item_id"]
    before = None if rev["before_json"] is None else json.loads(rev["before_json"])
    after = None if rev["after_json"] is None else json.loads(rev["after_json"])
    current = snapshot(c, item_type, item_id)
    if before is None:  # 作ったものを取り消す = 消す
        if current is None:
            return  # すでに無い
        if any(current.get(k) != after.get(k) for k in _KEY_FIELDS if after and k in after):
            raise ConflictError(_conflict_text(item_type, current))
        target: dict[str, Any] | None = None
    elif after is None:  # 消したものを取り消す = 戻す(段階1では起きない。将来の削除のため)
        if current is not None:
            raise ConflictError(_conflict_text(item_type, current))
        target = before
    else:
        if current is None:
            raise ConflictError("取り消す記憶が、もうありません(完全に削除された可能性があります)")
        changed = [k for k in after if k not in _SKIP_FIELDS and before.get(k) != after.get(k)]
        if any(current.get(k) != after.get(k) for k in changed):
            raise ConflictError(_conflict_text(item_type, current))
        target = dict(current)
        for k in changed:
            target[k] = before.get(k)
    if target is None and item_type != "edge":
        # 点を消すときは、ほかの操作で張られた線も外す(端の無い線を残さない)。
        # 外した線もこの取り消しの中で記録するので、取り消しを取り消せば線も戻る
        for e in c.execute(
            "SELECT id FROM mem_edges WHERE src=? OR dst=?", (item_id, item_id)
        ).fetchall():
            with tracked(c, batch, "unlink", "edge", e["id"]):
                c.execute("DELETE FROM mem_edges WHERE id=?", (e["id"],))
    with tracked(c, batch, "undo", item_type, item_id):
        _write_row(c, item_type, item_id, target)


def item_text(item_type: str, row: dict[str, Any]) -> str:
    """記憶の文(事実の文・出来事の要約・ものの名前)。"""
    col = "label" if item_type == "entity" else TEXT_COLUMN.get(item_type, "")
    return str(row.get(col) or "")


def _conflict_text(item_type: str, row: dict[str, Any]) -> str:
    text = item_text(item_type, row) or item_type
    return (
        f"「{_short(str(text))}」は、この変更のあとにも変更されています。"
        "新しい方の変更から順に取り消してください"
    )


def _short(text: str) -> str:
    return text if len(text) <= _PREVIEW_CHARS else text[: _PREVIEW_CHARS - 1] + "…"


def _json_list(value: Any) -> list[str]:
    try:
        data = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return [str(x) for x in data] if isinstance(data, list) else []


# --- 画面・API からの操作(高い層) ---
class MemoryGraph:
    """記憶の窓(一覧・編集・忘れる・完全に削除・元に戻す)の操作。"""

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
        self, item_type: str, status: str = "active", limit: int = 500
    ) -> list[dict[str, Any]]:
        """一覧(新しい順)。status は active / archived(しまった)/ forgotten / superseded / all。

        entity(もの)は、話に出た回数が多い順(重要度)に、別名とつながりの数を付けて返す。
        """
        if _check_type(item_type) == "entity":
            return self._list_entities(status, limit)
        table = _table(item_type)
        # しまった記憶は行の status が active のままなので、ノードの status で絞る
        where = "" if status == "all" else "WHERE COALESCE(n.status, x.status)=:status"
        order = "x.rowid DESC" if item_type == "fact" else "x.ended_at DESC, x.rowid DESC"
        with connect(self._path) as c:
            rows = c.execute(
                f"SELECT x.*, n.origin FROM {table} x LEFT JOIN mem_nodes n ON n.id=x.id "
                f"{where} ORDER BY {order} LIMIT :limit",
                {"status": status, "limit": limit},
            ).fetchall()
        return [dict(r) for r in rows]

    def _list_entities(self, status: str, limit: int) -> list[dict[str, Any]]:
        where = "" if status == "all" else "AND n.status=:status"
        with connect(self._path) as c:
            rows = [
                dict(r)
                for r in c.execute(
                    "SELECT n.*, (SELECT COUNT(*) FROM mem_edges e WHERE e.status='active' "
                    "AND (e.src=n.id OR e.dst=n.id)) AS degree FROM mem_nodes n "
                    f"WHERE n.kind IN ({_ENTITY_IN}) {where} "
                    "ORDER BY n.importance DESC, n.updated_at DESC LIMIT :limit",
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

    def changes(self, limit: int = 50, actor: str | None = None) -> list[dict[str, Any]]:
        """最近の変更を、操作(batch)ごとに新しい順で。「元に戻す」の一覧に使う。"""
        with connect(self._path) as c:
            batches = c.execute(
                "SELECT batch_id, actor, reason, MIN(created_at) AS created_at, "
                "MAX(undone_by) AS undone_by, MIN(rowid) AS r FROM mem_revisions "
                "WHERE (:actor IS NULL OR actor=:actor) "
                "GROUP BY batch_id ORDER BY r DESC LIMIT :limit",
                {"actor": actor, "limit": limit},
            ).fetchall()
            out = []
            for b in batches:
                items = []
                for r in c.execute(
                    "SELECT action, item_type, item_id, before_json, after_json "
                    "FROM mem_revisions WHERE batch_id=? ORDER BY rowid",
                    (b["batch_id"],),
                ):
                    items.append(
                        {
                            "action": r["action"],
                            "item_type": r["item_type"],
                            "item_id": r["item_id"],
                            "before": _describe(r["item_type"], r["before_json"]),
                            "after": _describe(r["item_type"], r["after_json"]),
                        }
                    )
                out.append(
                    {
                        "batch_id": b["batch_id"],
                        "actor": b["actor"],
                        "reason": b["reason"],
                        "created_at": b["created_at"],
                        "undone_by": b["undone_by"],
                        "changes": items,
                    }
                )
        return out

    # --- 直す ---
    def edit(
        self, item_type: str, item_id: str, changes: dict[str, Any], changed: bool = False
    ) -> dict[str, Any]:
        """マスターが画面で直す。changes は直す列だけ(content/summary, category, importance,
        expires_at, pinned, valid_from)。

        事実の文を直したときは上書きしない: 直した文で新しい版を作り、古い版は「置き換え済み」にして
        supersedes の線でつなぐ(ADR 0116 論点6)。直した版は「マスターが確かめた」(confirmed)。
        文以外(分類・重要度・期限・固定・いつから)だけなら、その行を直す(変更前は履歴に残る)。

        changed(段階6): 文を直したのが「状況が変わった」ためか。True なら、古い版は
        「その日まで正しかった」(valid_to)、新しい版は「その日から」(valid_from。指定が無ければ
        今日)にする。False(間違いを直した)なら、新しい版は古い版の「いつから」を引き継ぐ。
        """
        _check_type(item_type)
        unknown = set(changes) - EDITABLE[item_type]
        if unknown:
            raise GraphError(f"直せない項目です: {', '.join(sorted(unknown))}")
        batch = Batch("master", "画面で直した")
        if item_type == "entity":
            return self._edit_entity(batch, item_id, changes)
        with connect(self._path) as c:
            row = snapshot(c, item_type, item_id)
            if row is None:
                raise NotFoundError("その記憶は見つかりません")
            if row["status"] != "active":
                raise GraphError(
                    "忘れた・置き換え済みの記憶は直せません。先に「思い出す」で戻してください"
                )
            text_col = TEXT_COLUMN[item_type]
            new_text = changes.get(text_col)
            target = item_id
            if item_type == "fact" and new_text is not None and new_text != row["content"]:
                if changed:
                    since = changes.get("valid_from") or local_day(now_iso())
                else:
                    since = changes.get("valid_from", row["valid_from"])
                target = self._new_version(c, batch, row, new_text, since, changed)
                origin: str | None = None
            elif new_text is not None and new_text != row[text_col]:
                origin = "confirmed"  # 出来事の文を直した = 確かめた
            else:
                origin = None
            sets = {k: v for k, v in changes.items() if k != text_col}
            if target != item_id:
                sets.pop("valid_from", None)  # 新しい版を作るときに入れた
            if item_type == "episode" and new_text is not None:
                sets["summary"] = new_text
            if sets or origin:
                with tracked(c, batch, "edit", item_type, target, origin=origin):
                    if sets:
                        if item_type == "fact":
                            sets["updated_at"] = now_iso()
                        cols = ", ".join(f"{k}=:{k}" for k in sets)
                        c.execute(
                            f"UPDATE {TABLES[item_type]} SET {cols} WHERE id=:id",
                            {**sets, "id": target},
                        )
                        if "summary" in sets:
                            index_text(c, item_type, target, sets["summary"])
        return {"batch_id": batch.id, "item_id": target}

    def _edit_entity(self, batch: Batch, item_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        """ものを直す(名前・種類・別名・重要度)。行をそのまま直す(変更前は履歴に残る)。

        名前・種類・別名を直したら「マスターが確かめた」(confirmed)にする。
        """
        if "kind" in changes and changes["kind"] not in ENTITY_KINDS:
            raise GraphError(f"種類は {', '.join(ENTITY_KINDS)} のどれかです")
        with connect(self._path) as c:
            row = snapshot(c, "entity", item_id)
            if row is None:
                raise NotFoundError("その記憶は見つかりません")
            if row["status"] != "active":
                raise GraphError("忘れたものは直せません。先に「思い出す」で戻してください")
            sets = {k: v for k, v in changes.items() if k != "aliases"}
            if {"label", "kind", "aliases"} & set(changes):
                sets["origin"] = "confirmed"
                sets["confidence"] = 1.0
            sets["updated_at"] = now_iso()
            if {"label", "kind", "aliases"} & set(changes):
                # 埋め込みの文(種類・名前・別名)が変わったので作り直す(関係の推測で使う)
                c.execute("DELETE FROM memory_embeddings WHERE item_id=?", (item_id,))
            with tracked(c, batch, "edit", "entity", item_id):
                cols = ", ".join(f"{k}=:{k}" for k in sets)
                c.execute(f"UPDATE mem_nodes SET {cols} WHERE id=:id", {**sets, "id": item_id})
                if "aliases" in changes:
                    label = str(sets.get("label", row["label"]))
                    c.execute("DELETE FROM mem_aliases WHERE node_id=?", (item_id,))
                    for a in dict.fromkeys(str(x).strip() for x in changes["aliases"]):
                        if a and a != label:
                            c.execute(
                                "INSERT INTO mem_aliases(node_id,alias,created_at) VALUES(?,?,?)",
                                (item_id, a, now_iso()),
                            )
        return {"batch_id": batch.id, "item_id": item_id}

    @staticmethod
    def _new_version(
        c: sqlite3.Connection,
        batch: Batch,
        old: dict[str, Any],
        text: str,
        valid_from: str | None = None,
        changed: bool = False,
    ) -> str:
        """直した文で新しい版を作り、古い版を置き換え済みにする。

        changed なら古い版に valid_to(= 新しい版の valid_from)を入れる(状況が変わった)。
        """
        nid = new_id()
        now = now_iso()
        with tracked(c, batch, "change" if changed else "revise", "fact", nid, origin="confirmed"):
            c.execute(
                "INSERT INTO facts(id,category,content,kind,confidence,importance,pinned,"
                "expires_at,source_message_ids,source_character_id,extractor_model,"
                "created_at,updated_at,valid_from) VALUES(?,?,?,'fact',1.0,?,?,?,?,?,NULL,?,?,?)",
                (
                    nid,
                    old["category"],
                    text,
                    old["importance"],
                    old["pinned"],
                    old["expires_at"],
                    old["source_message_ids"],
                    old["source_character_id"],
                    now,
                    now,
                    valid_from,
                ),
            )
            index_text(c, "fact", nid, text)
        with tracked(c, batch, "supersede", "fact", old["id"]):
            c.execute(
                "UPDATE facts SET status='superseded', superseded_by=?, updated_at=?, valid_to=? "
                "WHERE id=?",
                (nid, now, valid_from if changed else None, old["id"]),
            )
        add_edge(
            c,
            batch,
            nid,
            old["id"],
            "supersedes",
            origin="confirmed",
            rationale="マスターが画面で直した(状況が変わった)"
            if changed
            else "マスターが画面で直した",
        )
        return nid

    def set_status(self, item_type: str, item_id: str, status: str) -> dict[str, Any]:
        """忘れる(forgotten)/ しまう(archived)/ 思い出す(active に戻す)。

        忘れても、しまっても、行も原文も残る。しまうのは事実と出来事だけ(段階5)。
        active に戻すと、しまった印も外す。
        """
        _check_type(item_type)
        if status not in ("active", "forgotten", "archived"):
            raise GraphError("状態は active / forgotten / archived のどれかです")
        if status == "archived" and item_type not in TEXT_COLUMN:
            raise GraphError("しまえるのは事実と出来事だけです")
        action = {"forgotten": "forget", "archived": "archive", "active": "restore"}[status]
        reason = {
            "forgotten": "画面で忘れさせた",
            "archived": "画面でしまった",
            "active": "画面で思い出させた",
        }[status]
        batch = Batch("master", reason)
        with connect(self._path) as c:
            row = snapshot(c, item_type, item_id)
            if row is None:
                raise NotFoundError("その記憶は見つかりません")
            if row["status"] == "superseded" and status == "active":
                raise GraphError("置き換え済みの古い版は戻せません。新しい版を直してください")
            if status == "archived" and row["status"] != "active":
                raise GraphError("しまえるのは、使っている記憶だけです")
            with tracked(c, batch, action, item_type, item_id):
                if status == "archived":
                    c.execute(
                        f"UPDATE {TABLES[item_type]} SET archived_at=? WHERE id=?",
                        (now_iso(), item_id),
                    )
                else:
                    stamped = item_type in ("fact", "entity")  # 出来事の表には更新日時が無い
                    sets = "status=?" + (", updated_at=?" if stamped else "")
                    if item_type in TEXT_COLUMN and status == "active":
                        sets += ", archived_at=NULL"
                    args: list[Any] = [status] + ([now_iso()] if stamped else [])
                    c.execute(f"UPDATE {TABLES[item_type]} SET {sets} WHERE id=?", (*args, item_id))
        return {"batch_id": batch.id, "item_id": item_id}

    def archive(self, items: Sequence[tuple[str, str]], reason: str) -> str | None:
        """整理係が記憶をしまう(段階5)。1回の整理で1つの操作にまとめる(まとめて取り消せる)。

        しまうのは「軽い変更」なので提案にせず自動で行う(設計書 §6。マスターの決定 2026-11-29)。
        しまった記憶を返答に使ったら、次の整理で戻す(restore_used)。戻り値は操作の ID。
        """
        return self._set_archived(items, reason, archived=True)

    def restore_used(self, reason: str) -> tuple[str | None, int]:
        """しまったあとで、返答に使った(参照履歴にある)記憶を戻す。(操作の ID, 件数)。"""
        with connect(self._path) as c:
            rows = c.execute(
                "SELECT DISTINCT r.item_type, r.item_id FROM recall_traces r "
                "JOIN turn_logs t ON t.id=r.turn_id "
                "LEFT JOIN facts f ON r.item_type='fact' AND f.id=r.item_id "
                "LEFT JOIN episodes e ON r.item_type='episode' AND e.id=r.item_id "
                "WHERE COALESCE(f.archived_at, e.archived_at) IS NOT NULL "
                "AND t.started_at >= COALESCE(f.archived_at, e.archived_at)"
            ).fetchall()
        items = [(r[0], r[1]) for r in rows]
        return self._set_archived(items, reason, archived=False), len(items)

    def _set_archived(
        self, items: Sequence[tuple[str, str]], reason: str, *, archived: bool
    ) -> str | None:
        if not items:
            return None
        batch = Batch("organizer", reason)
        now = now_iso()
        with connect(self._path) as c:
            for item_type, item_id in items:
                if item_type not in TEXT_COLUMN:
                    continue
                with tracked(c, batch, "archive" if archived else "unarchive", item_type, item_id):
                    c.execute(
                        f"UPDATE {TABLES[item_type]} SET archived_at=? WHERE id=?",
                        (now if archived else None, item_id),
                    )
        return batch.id

    def confirm(self, item_type: str, item_id: str) -> dict[str, Any]:
        """「合っている」と確かめる。推測(inference)は事実になり、確かさは 1.0 になる。"""
        _check_type(item_type)
        batch = Batch("master", "画面で確かめた")
        with connect(self._path) as c:
            if snapshot(c, item_type, item_id) is None:
                raise NotFoundError("その記憶は見つかりません")
            with tracked(c, batch, "confirm", item_type, item_id, origin="confirmed"):
                if item_type == "fact":
                    c.execute(
                        "UPDATE facts SET kind='fact', confidence=1.0, updated_at=? WHERE id=?",
                        (now_iso(), item_id),
                    )
                elif item_type == "entity":  # ものはノードの行そのものを直す
                    c.execute(
                        "UPDATE mem_nodes SET origin='confirmed', confidence=1.0, updated_at=? "
                        "WHERE id=?",
                        (now_iso(), item_id),
                    )
        return {"batch_id": batch.id, "item_id": item_id}

    # --- 推測の線を確かめる(段階3) ---
    def judge_edge(self, edge_id: str, correct: bool) -> dict[str, Any]:
        """AI が推測した関係(線)を、マスターが「合っている」「違う」と判断する。

        合っている → 確認済み(confirmed)にし、確かさを 1.0 に(画面で実線になる)。
        違う → 却下(rejected)にする。行は消さずに残し、同じ組を二度と推測しない。
        どちらも変更の記録に残るので、元に戻せる。
        """
        batch = Batch("master", "推測の関係を確かめた" if correct else "推測の関係を却下した")
        with connect(self._path) as c:
            _judge_edge(c, batch, edge_id, correct)
        return {"batch_id": batch.id, "item_id": edge_id}

    # --- 元に戻す ---
    def undo(self, batch_id: str) -> dict[str, Any]:
        """1回の操作(batch)をまとめて取り消す。取り消しも新しい操作として記録する。"""
        with connect(self._path) as c:
            revs = c.execute(
                "SELECT * FROM mem_revisions WHERE batch_id=? ORDER BY rowid DESC", (batch_id,)
            ).fetchall()
            if not revs:
                raise NotFoundError("その変更は見つかりません")
            if revs[0]["undone_by"]:
                raise GraphError("この変更は、もう取り消してあります")
            batch = Batch("master", f"取り消し({revs[0]['reason'] or revs[0]['actor']})")
            removed: list[str] = []
            kept: list[str] = []
            for rev in revs:  # 新しい変更から順に戻す(同じ操作の中の順番も逆にたどる)
                _revert(c, batch, rev)
                if rev["item_type"] in ITEM_TYPES:
                    exists = snapshot(c, rev["item_type"], rev["item_id"]) is not None
                    (kept if exists else removed).append(rev["item_id"])
            c.execute("UPDATE mem_revisions SET undone_by=? WHERE batch_id=?", (batch.id, batch_id))
            # 提案を承認した変更を取り消したら、その提案は未決に戻す(段階5。もう一度決められる)
            c.execute(
                "UPDATE mem_proposals SET status='pending', batch_id=NULL, decided_at=NULL "
                "WHERE batch_id=?",
                (batch_id,),
            )
        # 画面は、選んでいた記憶が消えたら(直した版の取り消しなど)、戻った方を選び直す
        return {
            "batch_id": batch.id,
            "reverted": len(revs),
            "removed": removed,
            "kept": [k for k in kept if k not in removed],
        }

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
                traced = sum(counts.values())
                # 段階4より前の返答は、なぜ入れたかの記録が無い(入れた記憶の ID だけある)
                r["traced"] = traced > 0
                r["n_items"] = traced or len(_json_list(r.pop("recalled")))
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
            recalled = _json_list(turn.pop("recalled"))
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
                it["edge_ids"] = _json_list(it["edge_ids"])
                edge_ids += [e for e in it["edge_ids"] if e not in edge_ids]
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
        nodes = {it["item_id"] for it in items}
        seeds = {it["seed_id"] for it in items if it.get("seed_id")}
        vias = {it["via_id"] for it in items if it.get("via_id")}
        return {
            "turn": turn,
            "items": items,
            "edges": edges,
            "nodes": sorted(nodes | seeds | vias),
            "seeds": sorted(seeds),
        }

    # --- 提案(段階5): 整理係が出した重複・食い違いを、マスターが決める ---
    def proposals(self, which: str = "open", limit: int = 200) -> list[dict[str, Any]]:
        """提案の一覧(新しい順)。which: open(未決・保留)/ decided(承認・却下)/ all。

        組の両方の記憶の今の中身を付ける(提案のあとで直した・忘れた記憶は status で分かる)。
        """
        statuses = {
            "open": ("pending", "held"),
            "decided": ("approved", "rejected"),
            "all": ("pending", "held", "approved", "rejected"),
        }.get(which)
        if statuses is None:
            raise GraphError("which は open / decided / all のどれかです")
        marks = ",".join("?" * len(statuses))
        with connect(self._path) as c:
            rows = [
                dict(r)
                for r in c.execute(
                    f"SELECT * FROM mem_proposals WHERE status IN ({marks}) "
                    "ORDER BY COALESCE(decided_at, created_at) DESC, rowid DESC LIMIT ?",
                    (*statuses, limit),
                )
            ]
            for r in rows:
                if r["item_type"] == "edge":
                    # 弱い推測の見直し: a_id が線の ID。組の両方には、線の両端の記憶を入れる
                    edge = _proposal_edge(c, r["a_id"])
                    r["edge"] = edge
                    for side, end in (("a", "src"), ("b", "dst")):
                        r[side] = (
                            _proposal_item(c, _item_type_of(edge[f"{end}_kind"]), edge[end])
                            if edge
                            else {"id": "", "text": None, "status": "deleted"}
                        )
                    continue
                r["a"] = _proposal_item(c, r["item_type"], r["a_id"])
                r["b"] = _proposal_item(c, r["item_type"], r["b_id"])
        return rows

    def decide_proposal(self, proposal_id: str, action: str) -> dict[str, Any]:
        """提案を決める。action:
        - keep_a / keep_b: その方を残し、もう片方を「古い版」にする(重複はまとめる、
          食い違いは片方を正しいとする)。ものは、別名とつながりを残す方へ移す
        - changed: 食い違い(事実)の「どちらも、その時は正しかった」(段階6)。新しい方を残し、
          古い方は「その日まで正しかった」(valid_to)版にする。どちらが新しいかは「いつから」、
          無ければ覚えた日で決める
        - confirm / remove: 弱い推測の関係の見直し(item_type = edge)。合っている → 確認済み、
          違う → 却下(思い出しで通らなくなる)
        - reject: 違う(別のこと・両方正しい。関係の見直しなら「そのまま残す」)。もう提案しない
        - hold: 保留(あとで決める)
        承認(keep_*)の変更は変更の記録に残り、取り消すと提案は未決に戻る。
        """
        if action not in ("keep_a", "keep_b", "changed", "confirm", "remove", "reject", "hold"):
            raise GraphError(
                "action は keep_a / keep_b / changed / confirm / remove / reject / hold の"
                "どれかです"
            )
        with connect(self._path) as c:
            p = c.execute("SELECT * FROM mem_proposals WHERE id=?", (proposal_id,)).fetchone()
            if p is None or p["status"] == "clear":
                raise NotFoundError("その提案は見つかりません")
            if p["status"] in ("approved", "rejected"):
                raise GraphError(
                    "この提案は、もう決めてあります。先に「戻す」で未決に戻してください"
                )
            edge = p["item_type"] == "edge"
            pair_action = action in ("keep_a", "keep_b", "changed")
            edge_action = action in ("confirm", "remove")
            if (edge and pair_action) or (not edge and edge_action):
                raise GraphError(
                    "関係の見直しは confirm / remove、組の提案は keep_a / keep_b で決めます"
                )
            if action == "changed" and (p["kind"] != "conflict" or p["item_type"] != "fact"):
                raise GraphError("「変わった」は、事実の食い違いの提案だけで選べます")
            now = now_iso()
            if action in ("confirm", "remove"):
                # 弱い推測の見直し(段階5): 合っている → 確認済み / 違う → 却下(線を外す)
                why = (
                    "見直しの提案: 推測の関係を確かめた"
                    if action == "confirm"
                    else "見直しの提案: 推測の関係を外した"
                )
                batch = Batch("master", why)
                _judge_edge(c, batch, p["a_id"], action == "confirm")
                c.execute(
                    "UPDATE mem_proposals SET status='approved', decided_at=?, batch_id=? "
                    "WHERE id=?",
                    (now, batch.id, proposal_id),
                )
                return {
                    "proposal_id": proposal_id,
                    "status": "approved",
                    "batch_id": batch.id,
                    "item_id": p["a_id"],
                }
            if action in ("reject", "hold"):
                status = "rejected" if action == "reject" else "held"
                c.execute(
                    "UPDATE mem_proposals SET status=?, decided_at=? WHERE id=?",
                    (status, now if status == "rejected" else None, proposal_id),
                )
                return {"proposal_id": proposal_id, "status": status, "batch_id": None}
            keep, drop = (p["a_id"], p["b_id"]) if action == "keep_a" else (p["b_id"], p["a_id"])
            rows = {}
            for i in (keep, drop):
                row = snapshot(c, p["item_type"], i)
                if row is None or row["status"] != "active":
                    raise GraphError(
                        "どちらかの記憶が、提案のあとで変わっています(直した・忘れた)。"
                        "この提案は「違う」で閉じてください"
                    )
                rows[i] = row
            if action == "changed":
                keep, drop = _newer_first(rows[p["a_id"]], rows[p["b_id"]])
                why = "提案を承認: 状況が変わった(前の方も、その時は正しかった)"
            elif p["kind"] == "merge":
                why = "提案を承認: 同じこととしてまとめた"
            else:
                why = "提案を承認: 食い違いの片方を正しいとした"
            batch = Batch("master", why)
            if action == "changed":
                _change_fact(c, batch, rows[keep], rows[drop], why)
            elif p["item_type"] == "entity":
                _merge_entity(c, batch, keep, drop, why)
            else:
                _supersede_fact(c, batch, keep, drop, why)
            c.execute(
                "UPDATE mem_proposals SET status='approved', decided_at=?, batch_id=? WHERE id=?",
                (now, batch.id, proposal_id),
            )
        return {
            "proposal_id": proposal_id,
            "status": "approved",
            "batch_id": batch.id,
            "item_id": keep,
        }

    def reopen_proposal(self, proposal_id: str) -> dict[str, Any]:
        """決めた・保留した提案を未決に戻す。承認したものは、その変更を取り消してから戻す。"""
        with connect(self._path) as c:
            p = c.execute("SELECT * FROM mem_proposals WHERE id=?", (proposal_id,)).fetchone()
        if p is None or p["status"] == "clear":
            raise NotFoundError("その提案は見つかりません")
        if p["status"] == "approved" and p["batch_id"]:
            done = self.undo(p["batch_id"])  # 取り消すと undo の中で未決に戻る
            return {"proposal_id": proposal_id, "status": "pending", "batch_id": done["batch_id"]}
        with connect(self._path) as c:
            c.execute(
                "UPDATE mem_proposals SET status='pending', decided_at=NULL WHERE id=?",
                (proposal_id,),
            )
        return {"proposal_id": proposal_id, "status": "pending", "batch_id": None}

    # --- 完全に削除 ---
    def purge_preview(
        self, item_type: str, item_id: str, with_related: bool = False
    ) -> dict[str, Any]:
        """完全に削除すると何が消えるか(消す前に画面で見せる)。"""
        with connect(self._path) as c:
            items, messages, related = _purge_plan(c, _check_type(item_type), item_id, with_related)
            return {
                "items": [_brief(c, t, i) for t, i in sorted(items)],
                "messages": len(messages),
                "related": [_brief(c, t, i) for t, i in sorted(related)],
            }

    def purge(self, item_type: str, item_id: str, with_related: bool = False) -> dict[str, int]:
        """完全に削除する(取り消せない)。

        消すもの: その記憶と、その古い版・新しい版、元になった会話の原文、検索の索引と埋め込み、
        つながり(エッジ)、変更の記録。with_related なら、同じ原文から作られたほかの記憶も消す。
        残すもの: 「いつ、何の種類を消したか」だけの印(mem_deletions。文は残さない)。
        """
        with connect(self._path) as c:
            # 消した場所を 0 で上書きする(ファイルの空き領域に文が残らないように)
            c.execute("PRAGMA secure_delete=ON")
            items, messages, _ = _purge_plan(c, _check_type(item_type), item_id, with_related)
            edges: set[str] = set()
            for _, i in items:
                edges |= {
                    r[0] for r in c.execute("SELECT id FROM mem_edges WHERE src=? OR dst=?", (i, i))
                }
            now = now_iso()
            for t, i in items:
                c.execute(f"DELETE FROM {TABLES[t]} WHERE id=?", (i,))
                c.execute("DELETE FROM memory_fts WHERE item_id=?", (i,))
                c.execute("DELETE FROM memory_embeddings WHERE item_id=?", (i,))
                c.execute("DELETE FROM mem_nodes WHERE id=?", (i,))
                c.execute("DELETE FROM mem_aliases WHERE node_id=?", (i,))
                c.execute("DELETE FROM mem_revisions WHERE item_id=?", (i,))
                c.execute(
                    "INSERT INTO mem_deletions(id,item_type,item_id,n_messages,deleted_at) "
                    "VALUES(?,?,?,?,?)",
                    (new_id(), t, i, len(messages) if i == item_id else 0, now),
                )
            for e in edges:
                c.execute("DELETE FROM mem_edges WHERE id=?", (e,))
                c.execute("DELETE FROM mem_revisions WHERE item_id=?", (e,))
            _forget_traces(c, {i for _, i in items}, edges)
            for _, i in items:  # 消した記憶についての提案と、話題の印も消す(段階5)
                c.execute("DELETE FROM mem_proposals WHERE a_id=? OR b_id=?", (i, i))
                c.execute("DELETE FROM mem_topic_members WHERE node_id=?", (i,))
            for e in edges:  # 消した線の見直しの提案
                c.execute("DELETE FROM mem_proposals WHERE item_type='edge' AND a_id=?", (e,))
            for m in messages:
                c.execute("DELETE FROM messages WHERE id=?", (m,))
            # キーワード検索の索引(FTS5)の中にも、消した文の断片が残らないようにする
            # (SQLite 3.44 より古いと使えない。そのときは索引の作り直しで消える)
            with suppress(sqlite3.OperationalError):
                c.execute("INSERT INTO memory_fts(memory_fts) VALUES('optimize')")
        return {"items": len(items), "messages": len(messages), "edges": len(edges)}


def _purge_plan(
    c: sqlite3.Connection, item_type: str, item_id: str, with_related: bool
) -> tuple[set[tuple[str, str]], set[str], set[tuple[str, str]]]:
    """(消す記憶, 消す原文の発言 ID, 同じ原文から作られたほかの記憶)。"""
    if snapshot(c, item_type, item_id) is None:
        raise NotFoundError("その記憶は見つかりません")
    items = _with_versions(c, {(item_type, item_id)})
    messages = _sources(c, items)
    related: set[tuple[str, str]] = set()
    if messages:
        for t, table in (("fact", "facts"), ("episode", "episodes")):
            for r in c.execute(f"SELECT id, source_message_ids FROM {table}"):
                if (t, r["id"]) not in items and messages & set(_json_list(r[1])):
                    related.add((t, r["id"]))
        related = _with_versions(c, related) - items
    if with_related:
        items |= related
        messages |= _sources(c, related)
    items |= _orphans(c, items)
    existing = {
        r[0] for m in messages for r in c.execute("SELECT id FROM messages WHERE id=?", (m,))
    }
    return items, existing, related


def _proposal_item(c: sqlite3.Connection, item_type: str, item_id: str) -> dict[str, Any]:
    """提案の画面に出す、組の片方の記憶の要点。完全に削除したものは status = deleted。"""
    row = snapshot(c, item_type, item_id)
    if row is None:
        return {"id": item_id, "text": None, "status": "deleted"}
    out = {
        "id": item_id,
        "text": item_text(item_type, row),
        "status": row["status"],
        "created_at": row.get("created_at"),
        "importance": row.get("importance"),
    }
    if item_type == "fact":
        out["category"] = row.get("category")
    else:
        out["kind"] = row.get("kind")
        out["aliases"] = row.get("aliases") or []
    return out


def _supersede_fact(c: sqlite3.Connection, batch: Batch, keep: str, drop: str, why: str) -> None:
    """事実 drop を keep の古い版にする(行は消さない。取り消せる)。"""
    now = now_iso()
    with tracked(c, batch, "merge", "fact", drop):
        c.execute(
            "UPDATE facts SET status='superseded', superseded_by=?, updated_at=? WHERE id=?",
            (keep, now, drop),
        )
    with tracked(c, batch, "confirm", "fact", keep, origin="confirmed"):
        # マスターが「こちらが正しい」と選んだので、確かめた記憶にする
        c.execute("UPDATE facts SET confidence=1.0, updated_at=? WHERE id=?", (now, keep))
    add_edge(c, batch, keep, drop, "supersedes", origin="confirmed", rationale=why)


def day_start(value: str | None) -> str | None:
    """ "YYYY" / "YYYY-MM" / "YYYY-MM-DD" / UTC 時刻を、その日付の初日("YYYY-MM-DD")にする。"""
    if not value:
        return None
    if "T" in value:
        return local_day(value)
    return "-".join([*value.split("-"), "01", "01"][:3])


def _period(n: dict[str, Any]) -> tuple[str | None, str | None, bool]:
    """グラフの点の「いつからいつまで」(期間で絞る画面用。段階6)と、期間で絞るときに出すか。

    - 事実: いつから(無ければ覚えた日)〜 いつまで(状況が変わった・予定の期限)
    - 出来事: 会話の始まり 〜 終わり
    - もの: 初めて出た日 〜(続いている)
    期間で絞るときに出さない(on_timeline = False)もの: 忘れた記憶、間違いだった古い版
    (置き換え済みで「いつまで」が無い)、まとめられたもの
    """
    status, kind = n["status"], n["kind"]
    if kind == "fact":
        start = day_start(n["valid_from"]) or local_day(n["created_at"])
        on = status != "forgotten" and (status != "superseded" or bool(n.get("changed_at")))
        return start, day_start(n["valid_to"]), on
    if kind == "episode":
        return day_start(n["valid_from"]), day_start(n["valid_to"]), status != "forgotten"
    return local_day(n["created_at"]), None, status in ("active", "archived")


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


def _when_key(row: dict[str, Any]) -> tuple[str, str]:
    """事実が「いつから」正しいかの並べ方。いつからが無ければ覚えた日。"""
    return (str(row.get("valid_from") or local_day(row.get("created_at"))), str(row["created_at"]))


def _newer_first(a: dict[str, Any], b: dict[str, Any]) -> tuple[str, str]:
    """2つの事実のうち (新しい方, 古い方) の ID。"""
    return (a["id"], b["id"]) if _when_key(a) >= _when_key(b) else (b["id"], a["id"])


def _change_fact(
    c: sqlite3.Connection, batch: Batch, new: dict[str, Any], old: dict[str, Any], why: str
) -> None:
    """古い事実を「状況が変わる前の版」にする(段階6)。

    新しい方に「いつから」が無ければ覚えた日にし、古い方は「その日まで正しかった」にする。
    """
    now = now_iso()
    since = new.get("valid_from") or local_day(new.get("created_at"))
    with tracked(c, batch, "change", "fact", old["id"]):
        c.execute(
            "UPDATE facts SET status='superseded', superseded_by=?, valid_to=?, updated_at=? "
            "WHERE id=?",
            (new["id"], since, now, old["id"]),
        )
    with tracked(c, batch, "confirm", "fact", new["id"], origin="confirmed"):
        c.execute(
            "UPDATE facts SET confidence=1.0, valid_from=?, updated_at=? WHERE id=?",
            (since, now, new["id"]),
        )
    add_edge(c, batch, new["id"], old["id"], "supersedes", origin="confirmed", rationale=why)


def _merge_entity(c: sqlite3.Connection, batch: Batch, keep: str, drop: str, why: str) -> None:
    """もの drop を keep へまとめる。名前と別名は keep の別名へ、つながりは keep へ移す。

    keep に同じ種類の線がすでにある相手への線は移さない(drop に残る。二重にしない)。
    drop は「古い版」にして、keep → drop の置き換えの線で結ぶ(取り消せる)。
    """
    k = snapshot(c, "entity", keep) or {}
    d = snapshot(c, "entity", drop) or {}
    now = now_iso()
    with tracked(c, batch, "merge", "entity", keep):
        names = [d.get("label"), *(d.get("aliases") or [])]
        for a in dict.fromkeys(str(x).strip() for x in names if x):
            if a and a != k.get("label"):
                c.execute(
                    "INSERT OR IGNORE INTO mem_aliases(node_id,alias,created_at) VALUES(?,?,?)",
                    (keep, a, now),
                )
        c.execute(
            "UPDATE mem_nodes SET importance=MAX(importance, ?), origin='confirmed', "
            "confidence=1.0, updated_at=? WHERE id=?",
            (float(d.get("importance") or 0), now, keep),
        )
    for e in c.execute(
        "SELECT id, src, dst, type FROM mem_edges WHERE (src=? OR dst=?) "
        "AND NOT ((src=? AND dst=?) OR (src=? AND dst=?))",
        (drop, drop, keep, drop, drop, keep),
    ).fetchall():
        other = e["dst"] if e["src"] == drop else e["src"]
        if has_edge(c, keep, other, e["type"]):
            continue
        with tracked(c, batch, "edit", "edge", e["id"]):
            col = "src" if e["src"] == drop else "dst"
            c.execute(
                f"UPDATE mem_edges SET {col}=?, updated_at=? WHERE id=?", (keep, now, e["id"])
            )
    with tracked(c, batch, "merge", "entity", drop):
        c.execute("UPDATE mem_nodes SET status='superseded', updated_at=? WHERE id=?", (now, drop))
    # 名前が変わったので、埋め込みを作り直す(関係の推測の候補探しで使う)
    c.execute("DELETE FROM memory_embeddings WHERE item_id=?", (keep,))
    add_edge(c, batch, keep, drop, "supersedes", origin="confirmed", rationale=why)


def _judge_edge(c: sqlite3.Connection, batch: Batch, edge_id: str, correct: bool) -> None:
    """推測の線を確認済みにする / 却下する(変更の記録に残る)。"""
    row = snapshot(c, "edge", edge_id)
    if row is None:
        raise NotFoundError("その関係は見つかりません")
    if row["status"] != "active":
        raise GraphError("この関係は、もう使っていません")
    action = "confirm" if correct else "reject"
    with tracked(c, batch, action, "edge", edge_id):
        if correct:
            c.execute(
                "UPDATE mem_edges SET origin='confirmed', confidence=1.0, updated_at=? WHERE id=?",
                (now_iso(), edge_id),
            )
        else:
            c.execute(
                "UPDATE mem_edges SET status='rejected', updated_at=? WHERE id=?",
                (now_iso(), edge_id),
            )


def _proposal_edge(c: sqlite3.Connection, edge_id: str) -> dict[str, Any] | None:
    """見直しの提案の線の要点(両端の記憶の文も)。完全に削除した線は None。"""
    row = c.execute(
        "SELECT e.id, e.type, e.origin, e.confidence, e.status, e.rationale, e.created_at, "
        "e.src, e.dst, s.kind AS src_kind, d.kind AS dst_kind FROM mem_edges e "
        "LEFT JOIN mem_nodes s ON s.id=e.src LEFT JOIN mem_nodes d ON d.id=e.dst WHERE e.id=?",
        (edge_id,),
    ).fetchone()
    return None if row is None else dict(row)


def _forget_traces(c: sqlite3.Connection, ids: set[str], edges: set[str]) -> None:
    """完全に削除した記憶・線を、参照履歴からも外す。

    その記憶を入れた行は消す。種・経由した「もの」・通った線として出てくるだけの行は、
    記憶自体は使われたので残し、消したものへの参照だけを外す。
    """
    for i in ids:
        c.execute("DELETE FROM recall_traces WHERE item_id=?", (i,))
        c.execute("UPDATE recall_traces SET seed_id=NULL WHERE seed_id=?", (i,))
        c.execute("UPDATE recall_traces SET via_id=NULL WHERE via_id=?", (i,))
    for e in edges:
        for r in c.execute(
            "SELECT turn_id, position, edge_ids FROM recall_traces WHERE edge_ids LIKE ?",
            (f'%"{e}"%',),
        ).fetchall():
            kept = [x for x in _json_list(r["edge_ids"]) if x != e]
            c.execute(
                "UPDATE recall_traces SET edge_ids=? WHERE turn_id=? AND position=?",
                (json.dumps(kept), r["turn_id"], r["position"]),
            )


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


def _node_brief(c: sqlite3.Connection, node_id: str) -> dict[str, Any]:
    row = c.execute("SELECT kind, label, status FROM mem_nodes WHERE id=?", (node_id,)).fetchone()
    if row is None:
        return {"kind": None, "label": None, "status": "deleted"}
    return dict(row)


def _item_type_of(kind: str | None) -> str:
    if kind in ("fact", "episode"):
        return str(kind)
    return "entity" if kind else "fact"


def _orphans(c: sqlite3.Connection, items: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """消す記憶だけにつながっている「もの」(人物・概念など)。

    ものは会話から取り出した名前なので、元の記憶を完全に削除したら、ほかの記憶とつながらない
    ものも一緒に消す(名前が会話の断片として残らないように)。
    """
    ids = {i for _, i in items}
    out: set[tuple[str, str]] = set()
    for _, i in items:
        for r in c.execute(
            "SELECT n.id FROM mem_edges e JOIN mem_nodes n ON n.id = CASE WHEN e.src=? "
            f"THEN e.dst ELSE e.src END WHERE (e.src=? OR e.dst=?) AND n.kind IN ({_ENTITY_IN})",
            (i, i, i),
        ).fetchall():
            if r["id"] in ids:
                continue
            others = {
                x[0]
                for x in c.execute(
                    "SELECT CASE WHEN src=? THEN dst ELSE src END FROM mem_edges "
                    "WHERE src=? OR dst=?",
                    (r["id"], r["id"], r["id"]),
                )
            }
            if others <= ids:
                out.add(("entity", r["id"]))
    return out


def _with_versions(c: sqlite3.Connection, start: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """事実の古い版・新しい版(置き換えの鎖)も含めた集合。同じ中身が別の版に残らないように。"""
    out: set[tuple[str, str]] = set()
    queue = list(start)
    while queue:
        key = queue.pop()
        if key in out:
            continue
        out.add(key)
        t, i = key
        if t != "fact":
            continue
        row = c.execute("SELECT superseded_by FROM facts WHERE id=?", (i,)).fetchone()
        if row and row[0]:
            queue.append(("fact", row[0]))
        queue += [
            ("fact", r[0]) for r in c.execute("SELECT id FROM facts WHERE superseded_by=?", (i,))
        ]
    return out


def _sources(c: sqlite3.Connection, items: set[tuple[str, str]]) -> set[str]:
    out: set[str] = set()
    for t, i in items:
        if t == "entity":  # ものには出典の発言が無い(出来事・事実の側にある)
            continue
        row = c.execute(f"SELECT source_message_ids FROM {TABLES[t]} WHERE id=?", (i,)).fetchone()
        if row:
            out |= set(_json_list(row[0]))
    return out


def _brief(c: sqlite3.Connection, item_type: str, item_id: str) -> dict[str, Any]:
    row = snapshot(c, item_type, item_id) or {}
    return {
        "item_type": item_type,
        "item_id": item_id,
        "text": item_text(item_type, row),
        "status": row.get("status"),
    }


def _describe(item_type: str, raw: str | None) -> dict[str, Any] | None:
    """変更の一覧に出す短い説明。画面が「何が変わったか」だけを見せられるよう、要点の列だけ。"""
    if raw is None:
        return None
    data = json.loads(raw)
    if item_type == "edge":
        return {"text": data.get("type"), "status": data.get("status")}
    return {
        "text": _short(item_text(item_type, data)),
        "status": data.get("status"),
        "pinned": bool(data.get("pinned")),
        "importance": data.get("importance"),
        "origin": data.get("origin"),
    }


def _check_type(item_type: str) -> str:
    if item_type not in ITEM_TYPES:
        raise GraphError("種類は fact / episode / entity のどれかです")
    return item_type


def _table(item_type: str) -> str:
    return TABLES[_check_type(item_type)]
