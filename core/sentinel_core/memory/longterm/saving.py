"""記憶づくりの結果を保存する(出来事・事実・もの・訂正・キャラ自身の事実)。

1回の記憶づくりの結果は、1トランザクションでまとめて書く。
"""

from __future__ import annotations

import json
import sqlite3

from sentinel_core.emotion import judge
from sentinel_core.memory import graph
from sentinel_core.memory.longterm.base import StoreBase, _new_id
from sentinel_core.memory.longterm.models import (
    Correction,
    Extraction,
    NewEntity,
    NewFact,
    PendingMessage,
)
from sentinel_core.memory.longterm.text import is_similar
from sentinel_core.memory.store import now_iso


class SavingMixin(StoreBase):
    """LongTermStore の一部。記憶づくりの結果を保存する。"""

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
