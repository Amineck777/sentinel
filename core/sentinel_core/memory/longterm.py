"""長期記憶(出来事と事実)の読み書き(ADR 0116 の PR2)。

表の形は store.py の版5。ここは「記憶づくりの結果を保存する」「探す」「一覧する」を受け持つ。
原文(messages)は読むだけで、書き換えない(原文は消さない一次記録。ADR 0105)。

保存の決まり:
- 1回の記憶づくり(1つの会話のまとまり)の結果は、1トランザクションでまとめて書く。
  途中で失敗・中断しても、半端な記憶が残らない
- 事実の訂正は上書きしない。古い方を superseded にして、新しい方を superseded_by で指す
- キーワード検索の索引(memory_fts)は、出来事・事実を書くのと同じトランザクションで足す
- 出来事・事実を書くときは、記憶のグラフの係(memory/graph/)の tracked を通す。
  グラフのノードを同じトランザクションでそろえ、変更の記録(取り消しに使う)も残すため
"""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
import uuid
from array import array
from collections.abc import Collection, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sentinel_core.emotion import judge
from sentinel_core.emotion.judge import BreakAffect
from sentinel_core.memory import graph
from sentinel_core.memory.store import now_iso

log = logging.getLogger("sentinel.memory")

# 事実の分類。記憶づくりの LLM にもこの中から選ばせる(それ以外は other に寄せる)
FACT_CATEGORIES = (
    "profile",  # 名前・年齢・住んでいる所など
    "preference",  # 好き・嫌い・苦手
    "plan",  # 予定
    "promise",  # 約束(エヴァとの約束も含む)
    "work",  # 仕事・学業
    "health",  # 体調・健康
    "relationship",  # 人間関係
    "habit",  # 習慣
    "other",
)


@dataclass
class NewEpisode:
    summary: str
    importance: float
    source_message_ids: list[str]


@dataclass
class NewFact:
    category: str
    content: str
    kind: str  # "fact"(本人が言った)/ "inference"(推測)
    confidence: float
    importance: float
    expires_at: str | None
    source_message_ids: list[str]
    # この事実が述べている「もの」の名前(NewEntity.name か別名)。グラフで事実 → ものの線にする
    about: list[str] = field(default_factory=list)
    # いつから正しいか(段階6。"YYYY" / "YYYY-MM" / "YYYY-MM-DD")。会話で言われたときだけ
    valid_from: str | None = None


@dataclass
class NewEntity:
    """会話に出てきた人物・組織・場所・概念・目標(記憶のグラフ 段階3)。"""

    name: str
    kind: str  # graph.ENTITY_KINDS のどれか
    aliases: list[str] = field(default_factory=list)


@dataclass
class Correction:
    fact_id: str  # 訂正される既存の事実の ID(DB の本物の ID)
    # "replace"(間違いだった・言い直した)/ "change"(前は正しかったが、状況が変わった。段階6)/
    # "forget"
    action: str
    new_content: str | None = None
    valid_from: str | None = None  # change のとき: いつから変わったか(分からなければ会話の日)


@dataclass
class Extraction:
    """記憶づくり1回分の結果(memory/extractor.py が作る)。"""

    episode: NewEpisode | None
    facts: list[NewFact] = field(default_factory=list)
    corrections: list[Correction] = field(default_factory=list)
    entities: list[NewEntity] = field(default_factory=list)
    # キャラの気持ちと関係の変化(疑似感情 PR4、emotion/judge.py)。キャラなし・読めなければ None
    affect: BreakAffect | None = None
    # 保存した出来事の ID(save_extraction が書き込む)。気持ち・関係の履歴を出来事につなぐため
    episode_id: str | None = None


@dataclass
class PendingMessage:
    """まだ記憶にしていない発言。rowid は「どこまで記憶にしたか」の目印に使う。"""

    rowid: int
    id: str
    role: str
    content: str
    created_at: str


@dataclass
class MemoryHit:
    """検索で見つかった記憶1件。score は小さいほど良い(FTS5 の bm25 の流儀)。"""

    item_type: str  # "fact" / "episode"
    item_id: str
    text: str
    score: float  # キーワード検索は bm25、意味の検索はコサイン距離(0 = 同じ向き、2 = 逆向き)


@dataclass
class Link:
    """記憶から出ている線1本と、その先の記憶(思い出すときに関係をたどるのに使う)。"""

    edge_id: str
    type: str  # mentions / similar_to / causes など
    origin: str  # extracted / inferred / confirmed など
    confidence: float
    other_id: str
    other_kind: str  # fact / episode / person など
    other_character_id: str | None


def _new_id() -> str:
    return uuid.uuid4().hex


def pack_vector(vec: Sequence[float]) -> bytes:
    """埋め込みを float32 の並びの BLOB にする(sqlite-vec が読む形と同じ)。"""
    return array("f", vec).tobytes()


def unpack_vector(blob: bytes) -> list[float]:
    a = array("f")
    a.frombytes(blob)
    return a.tolist()


def cosine_distance(a: Sequence[float], b: Sequence[float]) -> float:
    """sqlite-vec が使えないときの代わり(Python で計算。件数が少なければ十分速い)。"""
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 1.0
    return 1.0 - dot / (na * nb)


# 意味の検索で、有効な記憶だけを、今のキャラが思い出してよい範囲で読む SQL。
# 事実は全キャラ共有、出来事はそのキャラのものだけ(論点5)。:episodes=0 なら出来事を除く
_VEC_ROWS = (
    "FROM memory_embeddings e "
    "LEFT JOIN facts f ON e.item_type='fact' AND f.id=e.item_id "
    "LEFT JOIN episodes ep ON e.item_type='episode' AND ep.id=e.item_id "
    "WHERE e.model=:model AND e.dim=:dim AND ("
    " (e.item_type='fact' AND f.status='active') OR "
    " (:episodes=1 AND e.item_type='episode' AND ep.status='active' "
    "  AND (:any_character=1 OR ep.character_id IS :character_id)))"
)


class LongTermStore:
    def __init__(self, db_path: Path) -> None:
        # テーブルは Store(store.py)が起動時に版6まで作ってある前提。同じファイルを開く
        self._path = db_path
        # sqlite-vec(SQLite の拡張)を読み込めるか。最初に試したときに決める。
        # 読み込めない環境(拡張を禁止した Python など)では、距離を Python で計算する
        self._vec_ok: bool | None = None

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """接続を開き、ブロックの終わりで commit(例外なら rollback)して閉じる。"""
        with closing(sqlite3.connect(self._path)) as c, c:
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            yield c

    @contextmanager
    def _vec_tx(self) -> Iterator[tuple[sqlite3.Connection, bool]]:
        """_tx と同じだが、sqlite-vec を読み込んだ接続を渡す。(接続, 読み込めたか)。"""
        with self._tx() as c:
            ok = self._vec_ok is not False and _load_sqlite_vec(c)
            if self._vec_ok is None:
                self._vec_ok = ok
                if not ok:
                    log.warning(
                        "sqlite-vec を読み込めません。意味の検索の距離は Python で計算します"
                    )
            yield c, ok

    # --- 記憶にしていない発言 ---
    def watermark(self, session_id: str) -> int:
        """そのセッションで、記憶にし終えた発言の rowid の最大値(まだ無ければ 0)。

        失敗(failed)の記録は目印にしない(次の機会にやり直すため)。
        ただし同じ範囲で3回失敗したら skipped を書いて先へ進む(scheduler.py)。
        """
        with self._tx() as c:
            row = c.execute(
                "SELECT MAX(to_rowid) FROM memory_jobs "
                "WHERE session_id=? AND status IN ('done','skipped')",
                (session_id,),
            ).fetchone()
        return int(row[0] or 0)

    def pending_messages(self, session_id: str) -> list[PendingMessage]:
        """そのセッションで、まだ記憶にしていない発言(古い順)。"""
        mark = self.watermark(session_id)
        with self._tx() as c:
            rows = c.execute(
                "SELECT rowid, id, role, content, created_at FROM messages "
                "WHERE session_id=? AND rowid>? AND role IN ('user','assistant') "
                "ORDER BY rowid",
                (session_id, mark),
            ).fetchall()
        return [PendingMessage(r[0], r[1], r[2], r[3], r[4]) for r in rows]

    def sessions_with_pending(self) -> list[tuple[str, str | None]]:
        """記憶にしていない発言が残っているセッション(session_id, character_id)。古い順。"""
        with self._tx() as c:
            rows = c.execute(
                "SELECT s.id, s.character_id FROM sessions s "
                "WHERE EXISTS (SELECT 1 FROM messages m WHERE m.session_id=s.id "
                "  AND m.role IN ('user','assistant') AND m.rowid > COALESCE("
                "    (SELECT MAX(j.to_rowid) FROM memory_jobs j WHERE j.session_id=s.id "
                "     AND j.status IN ('done','skipped')), 0)) "
                "ORDER BY s.updated_at, s.rowid"
            ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def failure_count(self, session_id: str, from_rowid: int) -> int:
        """同じ範囲(開始の rowid が同じ)で記憶づくりに失敗した回数。"""
        with self._tx() as c:
            row = c.execute(
                "SELECT COUNT(*) FROM memory_jobs "
                "WHERE session_id=? AND from_rowid=? AND status='failed'",
                (session_id, from_rowid),
            ).fetchone()
        return int(row[0])

    # --- 記憶づくりの結果を保存 ---
    def save_extraction(
        self,
        *,
        session_id: str,
        character_id: str | None,
        messages: list[PendingMessage],
        result: Extraction,
        model: str | None,
        started_at: str,
        duration_ms: int,
    ) -> dict[str, int]:
        """1回分の結果と、その記録(memory_jobs)を1トランザクションで書く。件数を返す。"""
        now = now_iso()
        counts = {"episodes": 0, "facts": 0, "corrections": 0, "entities": 0}
        # 1回の記憶づくりで変えたものは、まとめて取り消せる1つの操作にする
        batch = graph.Batch("extractor", f"記憶づくり({model or '不明なモデル'})")
        # この会話に出てきた事実(新しく覚えた・再確認した・訂正した)。出来事とつなぐ。
        # (事実の ID, 文, 述べている「もの」の名前)。文と名前は、事実 → ものの線に使う
        mentioned: list[tuple[str, str, list[str]]] = []
        with self._tx() as c:
            eid: str | None = None
            if result.episode is not None:
                eid = _new_id()
                with graph.tracked(c, batch, "create", "episode", eid):
                    self._insert_episode(
                        c, eid, session_id, character_id, messages, result, model, now
                    )
                counts["episodes"] = 1
            result.episode_id = eid
            # 似た事実がすでにあれば足さない(会話のまとまりごとに同じ事実が何度も出るため)。
            # 代わりに既存の方を「再確認した」として、更新日時と確かさを上げる
            known = [
                (r["id"], r["content"], float(r["confidence"]))
                for r in c.execute(
                    "SELECT id, content, confidence FROM facts WHERE status='active'"
                )
            ]
            for fact in result.facts:
                same = next((k for k in known if is_similar(k[1], fact.content)), None)
                if same is not None:
                    with graph.tracked(c, batch, "reconfirm", "fact", same[0]):
                        # しまっていた事実なら、また話に出たので戻す(段階5)
                        c.execute(
                            "UPDATE facts SET confidence=?, updated_at=?, archived_at=NULL "
                            "WHERE id=?",
                            (max(same[2], fact.confidence), now, same[0]),
                        )
                    mentioned.append((same[0], same[1], fact.about))
                    continue
                fid = self._insert_fact(c, batch, fact, character_id, model, now)
                mentioned.append((fid, fact.content, fact.about))
                known.append((fid, fact.content, fact.confidence))  # 同じ回の中の重複も防ぐ
                counts["facts"] += 1
            # キャラ自身の事実(疑似感情 PR5)。似たものがすでにあれば足さない
            if result.affect and result.affect.self_facts and character_id:
                counts["facts"] += self._save_self_facts(
                    c, batch, result.affect.self_facts, character_id, messages, model, now
                )
            for corr in result.corrections:
                changed = self._apply_correction(c, batch, corr, character_id, model, now, messages)
                if changed is not None:
                    counts["corrections"] += 1
                    mentioned.append((changed, corr.new_content or "", []))
            # 記憶のグラフの線(段階2): 出来事の時間の順と、出来事 → 出てきた事実
            if eid is not None:
                graph.link_precedes(c, batch, eid)
                for fid in dict.fromkeys(m[0] for m in mentioned):  # 重複を除き、順は保つ
                    graph.link_mentions(c, batch, eid, fid)
            # 段階3: 出てきた人物・概念など(名寄せして足す)と、出来事・事実からの線
            counts["entities"] = self._save_entities(c, batch, eid, result.entities, mentioned)
            c.execute(
                "INSERT INTO memory_jobs(id,session_id,character_id,from_rowid,to_rowid,status,"
                "model,n_episodes,n_facts,n_corrections,started_at,duration_ms) "
                "VALUES(?,?,?,?,?,'done',?,?,?,?,?,?)",
                (
                    _new_id(),
                    session_id,
                    character_id,
                    messages[0].rowid,
                    messages[-1].rowid,
                    model,
                    counts["episodes"],
                    counts["facts"],
                    counts["corrections"],
                    started_at,
                    duration_ms,
                ),
            )
        return counts

    @staticmethod
    def _save_entities(
        c: sqlite3.Connection,
        batch: graph.Batch,
        eid: str | None,
        entities: list[NewEntity],
        mentioned: list[tuple[str, str, list[str]]],
    ) -> int:
        """ものを名寄せして足し、出来事 → もの、事実 → もの の線を張る。新しく作った数を返す。

        事実 → ものは、LLM が about に挙げた名前か、事実の文にその名前(別名)が入っているとき。
        文で探すのはこの会話で出てきたものだけ(短い名前が無関係な事実に当たりすぎないように)。
        """
        if not entities:
            return 0
        index = graph.entity_index(c)
        created = 0
        here: dict[str, str] = {}  # 名前の鍵 → この会話のものの ID
        for ent in entities:
            nid, new = graph.upsert_entity(c, batch, ent.kind, ent.name, ent.aliases, index)
            created += new
            for n in [ent.name, *ent.aliases]:
                for k in graph.name_keys(n, ent.kind):
                    here.setdefault(k, nid)
            if eid is not None:
                graph.link_mentions(c, batch, eid, nid, "この会話で出てきた")
        for fid, text, about in mentioned:
            plain = graph.name_keys(text, "")  # 文を名前と同じ形(全角半角・空白)にそろえる
            body = next(iter(plain), "")
            targets = {here[k] for a in about for k in graph.name_keys(a, "person") if k in here}
            # 2文字以上の名前だけ、文の中に入っているかで探す(1文字だと当たりすぎる)
            targets |= {nid for k, nid in here.items() if len(k) >= 2 and k in body}
            for nid in targets:
                graph.link_mentions(c, batch, fid, nid, "この事実が触れている")
        return created

    def record_job(
        self,
        *,
        session_id: str,
        character_id: str | None,
        from_rowid: int,
        to_rowid: int,
        status: str,
        model: str | None,
        started_at: str,
        duration_ms: int | None,
        error: str | None,
    ) -> None:
        """記憶を作らなかった回(skipped / failed)の記録。"""
        with self._tx() as c:
            c.execute(
                "INSERT INTO memory_jobs(id,session_id,character_id,from_rowid,to_rowid,status,"
                "model,started_at,duration_ms,error) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    _new_id(),
                    session_id,
                    character_id,
                    from_rowid,
                    to_rowid,
                    status,
                    model,
                    started_at,
                    duration_ms,
                    error,
                ),
            )

    @staticmethod
    def _insert_episode(
        c: sqlite3.Connection,
        eid: str,
        session_id: str,
        character_id: str | None,
        messages: list[PendingMessage],
        result: Extraction,
        model: str | None,
        now: str,
    ) -> None:
        assert result.episode is not None
        # 区切りの判定(疑似感情)があれば、出来事に気持ちの形(PAD)を付け、
        # 強い気持ちが動いた出来事は少し大事にし、関係の節目なら種類を milestone にする
        emotions = result.affect.emotions if result.affect else []
        pad = judge.episode_pad(emotions)
        importance = judge.boosted_importance(result.episode.importance, emotions)
        kind = "milestone" if result.affect and result.affect.milestone else "normal"
        c.execute(
            "INSERT INTO episodes(id,character_id,session_id,started_at,ended_at,summary,"
            "importance,source_message_ids,extractor_model,created_at,"
            "pad_valence,pad_arousal,pad_dominance,kind) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                eid,
                character_id,
                session_id,
                messages[0].created_at,
                messages[-1].created_at,
                result.episode.summary,
                importance,
                json.dumps(result.episode.source_message_ids),
                model,
                now,
                pad[0] if pad else None,
                pad[1] if pad else None,
                pad[2] if pad else None,
                kind,
            ),
        )
        graph.index_text(c, "episode", eid, result.episode.summary)

    def _insert_fact(
        self,
        c: sqlite3.Connection,
        batch: graph.Batch,
        fact: NewFact,
        character_id: str | None,
        model: str | None,
        now: str,
        action: str = "create",
        origin: str | None = None,
    ) -> str:
        fid = _new_id()
        with graph.tracked(c, batch, action, "fact", fid, origin=origin):
            self._write_fact(c, fid, fact, character_id, model, now)
        return fid

    def _save_self_facts(
        self,
        c: sqlite3.Connection,
        batch: graph.Batch,
        contents: list[str],
        character_id: str,
        messages: list[PendingMessage],
        model: str | None,
        now: str,
    ) -> int:
        """キャラ自身について気づいたこと(subject=self)を、そのキャラの事実として足す。

        会話からの推測なので kind=inference、確かさ・大事さは控えめにする。
        記憶の窓に出るので、人格の設定とずれたものはマスターが「忘れる」で消せる。
        """
        known = [
            str(r["content"])
            for r in c.execute(
                "SELECT content FROM facts WHERE status='active' AND subject='self' "
                "AND source_character_id=?",
                (character_id,),
            )
        ]
        sources = [m.id for m in messages if m.role == "assistant"][-2:]
        added = 0
        for content in contents:
            if any(is_similar(k, content) for k in known):
                continue
            fact = NewFact(
                category="preference",
                content=content,
                kind="inference",
                confidence=0.6,
                importance=0.4,
                expires_at=None,
                source_message_ids=sources,
            )
            fid = _new_id()
            with graph.tracked(c, batch, "create", "fact", fid):
                self._write_fact(c, fid, fact, character_id, model, now, subject="self")
            known.append(content)
            added += 1
        return added

    @staticmethod
    def _write_fact(
        c: sqlite3.Connection,
        fid: str,
        fact: NewFact,
        character_id: str | None,
        model: str | None,
        now: str,
        subject: str = "master",
    ) -> None:
        c.execute(
            "INSERT INTO facts(id,category,content,kind,confidence,importance,expires_at,"
            "source_message_ids,source_character_id,extractor_model,created_at,updated_at,"
            "valid_from,subject) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                fid,
                fact.category,
                fact.content,
                fact.kind,
                fact.confidence,
                fact.importance,
                fact.expires_at,
                json.dumps(fact.source_message_ids),
                character_id,
                model,
                now,
                now,
                fact.valid_from,
                subject,
            ),
        )
        graph.index_text(c, "fact", fid, fact.content)

    def _apply_correction(
        self,
        c: sqlite3.Connection,
        batch: graph.Batch,
        corr: Correction,
        character_id: str | None,
        model: str | None,
        now: str,
        messages: list[PendingMessage],
    ) -> str | None:
        """既存の事実を置き換える/忘れる。

        変えた事実の ID(置き換えなら新しい版、忘れたならその事実)を返す。
        対象が有効な事実でなければ何もせず None。
        """
        old = c.execute(
            "SELECT * FROM facts WHERE id=? AND status='active'", (corr.fact_id,)
        ).fetchone()
        if old is None:
            return None
        if corr.action == "forget":
            # 忘れる = 思い出さないだけ。行も原文も残す(論点6の2。完全削除は画面から)
            with graph.tracked(c, batch, "forget", "fact", old["id"]):
                c.execute(
                    "UPDATE facts SET status='forgotten', updated_at=? WHERE id=?",
                    (now, old["id"]),
                )
            return str(old["id"])
        if corr.action in ("replace", "change") and corr.new_content:
            # 新しい事実を足し、古い方は「置き換え済み」にして新しい方を指す(上書きしない)。
            # change(状況が変わった)なら、古い方は「その日まで正しかった」(valid_to)、
            # 新しい方は「その日から」(valid_from)にする(段階6)。replace(間違いだった)なら
            # 「いつから」は古い方を引き継ぐ(始まった時期は変わらないため)
            changed = corr.action == "change"
            since = (
                (corr.valid_from or graph.local_day(messages[-1].created_at)) if changed else None
            )
            new_id = self._insert_fact(
                c,
                batch,
                NewFact(
                    category=old["category"],
                    content=corr.new_content,
                    kind="fact",
                    confidence=max(float(old["confidence"]), 0.8),  # 本人の訂正なので高め
                    importance=float(old["importance"]),
                    expires_at=old["expires_at"],
                    source_message_ids=[m.id for m in messages],
                    valid_from=since if changed else old["valid_from"],
                ),
                character_id,
                model,
                now,
                action="change" if changed else "correct",
                origin="stated",  # 会話での訂正 = マスター本人が言ったこと
            )
            with graph.tracked(c, batch, "supersede", "fact", old["id"]):
                c.execute(
                    "UPDATE facts SET status='superseded', superseded_by=?, updated_at=?, "
                    "valid_to=? WHERE id=?",
                    (new_id, now, since, old["id"]),
                )
            # 固定枠の指定は新しい方へ引き継ぐ
            if old["pinned"]:
                with graph.tracked(c, batch, "pin", "fact", new_id):
                    c.execute("UPDATE facts SET pinned=1 WHERE id=?", (new_id,))
            # 会話での訂正 = マスター本人が言ったこと
            graph.add_edge(
                c,
                batch,
                new_id,
                old["id"],
                "supersedes",
                origin="stated",
                rationale=(
                    "会話の中で、マスターの状況が変わった"
                    if changed
                    else "会話の中でマスターが訂正した"
                ),
                evidence=[m.id for m in messages],
            )
            return new_id
        return None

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

    def reset_derived(self) -> dict[str, int]:
        """長期記憶(出来事・事実・索引・記憶づくりの記録)をすべて消す。原文は残す。

        記憶は原文から作る二次記録なので、記憶づくりの指示文を直したときなどに、
        これで消してから作り直せる(ADR 0105・0116)。消した件数を返す。
        注意: 画面で直した事実や固定枠の指定、記憶のグラフ(ノード・関係・変更の記録)、
        参照履歴の道すじも消える(返答の観測ログ自体は残る)。
        完全に削除した印(mem_deletions)は残す(原文がもう無いので、作り直しても戻らない)。
        """
        out: dict[str, int] = {}
        tables = (
            "episodes",
            "facts",
            "memory_fts",
            "memory_jobs",
            "memory_embeddings",
            "mem_nodes",
            "mem_edges",
            "mem_aliases",
            "mem_revisions",
            "recall_traces",  # 参照履歴(消した記憶の ID しか指さなくなるため)
            "mem_proposals",  # 整理の提案(指す記憶が無くなる。作り直したら聞き直す)
            "mem_topics",  # 話題のまとまり(次の整理で作り直す)
            "mem_topic_members",
        )
        with self._tx() as c:
            for table in tables:
                out[table] = int(c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                c.execute(f"DELETE FROM {table}")
        return out

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._tx() as c:
            rows = c.execute(
                "SELECT * FROM memory_jobs ORDER BY rowid DESC LIMIT ?", (limit,)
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

    def is_confirmed(self, fact_id: str) -> bool:
        """マスターが画面で確かめた・直した事実か(自動のまとめの対象にしないため)。"""
        with self._tx() as c:
            row = c.execute("SELECT origin FROM mem_nodes WHERE id=?", (fact_id,)).fetchone()
        return bool(row) and row[0] == "confirmed"

    def failed_jobs(self, limit: int = 100) -> list[dict[str, Any]]:
        """失敗した記憶づくり(新しい順)。記憶の窓の「不具合の記録」で見せる。"""
        with self._tx() as c:
            rows = c.execute(
                "SELECT * FROM memory_jobs WHERE status='failed' ORDER BY rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    # --- キーワード検索 ---
    def search_keyword(
        self, query: str, character_id: str | None, limit: int = 10
    ) -> list[MemoryHit]:
        """キーワードで記憶を探す(ADR 0116 論点3 の片方。意味の検索は PR3)。

        - 事実は全キャラ共有、出来事は character_id のキャラのものだけ(論点5)
        - 3文字以上のかたまりは FTS5(trigram)で、2文字のかたまりは LIKE で探す
          (trigram は3文字未満の語を引けないため。「仕事」「映画」など)
        """
        trigrams, short_words = query_terms(query)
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


# 区切りとみなす文字(空白・句読点・記号)。この間の「かたまり」から検索語を作る
# (長音の「ー」は「コーヒー」のように語の中に出るので区切りにしない)
_SPLIT = re.compile(r"[\s、。,.!?！？「」『』()（）\[\]【】・:：;；\"'〜~]+")
# 漢字だけ・カタカナだけの並び。2文字の語(「仕事」「映画」「ゲーム」の一部など)を拾うため
_KANJI_OR_KATAKANA_RUN = re.compile(r"[\u4e00-\u9fff々]+|[\u30a1-\u30fa\u30fc]+")
# 3文字の窓をいくつまで使うか(長い発言で検索式が巨大にならないように)
MAX_TRIGRAMS = 64


# 似ているとみなす、3文字の窓の重なりの割合(Jaccard 係数)。高めにして「ほぼ同じ文」だけを拾う。
# 低くすると、短い文で別の事実まで同じと見てしまう(「猫を飼っている」と「犬を飼っている」は 0.67)。
# 別の事実を捨てるより、重複が残る方がまし(重複は画面で消せる。言い換えの重複は PR3 の意味の検索で)
SIMILAR_THRESHOLD = 0.8
# 比べる前に外す、どの事実にも付く言葉と記号
_FACT_NOISE = re.compile(r"マスターは|マスターが|[\s、。,.!?！？「」]")


def is_similar(a: str, b: str) -> bool:
    """2つの事実がほぼ同じ内容か(3文字の窓がどれだけ重なるかで見る)。"""
    ga, gb = _grams(_FACT_NOISE.sub("", a)), _grams(_FACT_NOISE.sub("", b))
    if not ga or not gb:
        return _FACT_NOISE.sub("", a) == _FACT_NOISE.sub("", b)
    return len(ga & gb) / len(ga | gb) >= SIMILAR_THRESHOLD


_ENTITY_KIND_NAME = {
    "person": "人物",
    "org": "組織",
    "place": "場所",
    "concept": "概念",
    "goal": "目標",
}


def entity_text(c: sqlite3.Connection, node_id: str, kind: str, label: str) -> str:
    """ものの埋め込みに使う文。「人物: 田中さん(別名: 田中部長)」の形。"""
    aliases = graph.aliases_of(c, node_id)
    text = f"{_ENTITY_KIND_NAME.get(kind, kind)}: {label}"
    return text + (f"(別名: {'、'.join(aliases)})" if aliases else "")


def _load_sqlite_vec(c: sqlite3.Connection) -> bool:
    """接続に sqlite-vec を読み込む。読み込めなければ False(意味の検索は Python で続ける)。"""
    try:
        import sqlite_vec

        c.enable_load_extension(True)
        try:
            sqlite_vec.load(c)
        finally:
            c.enable_load_extension(False)  # ほかの拡張を勝手に読み込ませない
    except Exception:
        return False
    return True


def _grams(text: str) -> set[str]:
    return {text[i : i + 3] for i in range(len(text) - 2)}


def query_terms(query: str) -> tuple[list[str], list[str]]:
    """検索語を作る。(3文字の窓の一覧, 2文字のかたまりの一覧)。

    日本語は単語の区切りが無いので、かたまりを3文字ずつずらして切り出す(trigram)。
    例: 「コーヒーが苦手」→「コーヒ」「ーヒー」「ヒーが」…
    """
    trigrams: list[str] = []
    short: list[str] = []
    for chunk in _SPLIT.split(query):
        if len(chunk) >= 3:
            for i in range(len(chunk) - 2):
                gram = chunk[i : i + 3]
                if gram not in trigrams:
                    trigrams.append(gram)
        elif len(chunk) == 2 and chunk not in short:
            short.append(chunk)
        # 文の中の2文字の漢字語・カタカナ語(「仕事の話」の「仕事」)も LIKE で探す。
        # 「仕事の」「事の話」の3文字窓だけでは「仕事が忙しい」に一致しないため
        for run in _KANJI_OR_KATAKANA_RUN.findall(chunk):
            if len(run) == 2 and run not in short:
                short.append(run)
    return trigrams[:MAX_TRIGRAMS], short
