"""手順5「学習データの候補を貯める」と、採用・書き出し(ADR 0129)。

候補は2種類。どちらも1晩5件まで(reflection.lora_good_max / lora_rewrite_max):
- good(よい返事): 機械の判定にすべて合格し、審査の点が高く、直後にマスターが訂正していない返事
- rewrite(書き直した返事): ぶれた返事を、人格の文と申し送りを見せて書き直させ、書き直しが
  機械の判定に合格したもの。学習では書き直しを正解、元の返事を悪い例(rejected)に使える

候補には実際の会話が入るので、外には出さない。学習データに入るのはマスターが記憶の窓で
採用したものだけ。書き出しは、主人格の学習データ(main_persona.jsonl)と同じ形の JSONL。
main_persona.jsonl に混ぜるのは手作業で、persona_private の check_dataset.py で確かめる。
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from sentinel_core.db.values import new_id
from sentinel_core.evals.rules import StyleRules, check_reply
from sentinel_core.llm.client import LLMClient, Message
from sentinel_core.llm.json_reply import json_object
from sentinel_core.memory.longterm.text import is_similar
from sentinel_core.reflection import llm_calls
from sentinel_core.reflection.days import to_iso
from sentinel_core.reflection.gather import ReplyItem

log = logging.getLogger("sentinel.reflection")

# 名前を伏せるときの置き換え(記憶にある人の名前 → これ)
MASK = "〇〇"
# 場面の説明(situation)に入れる、マスターの発言の長さ
SITUATION_CHARS = 40
# 名前として伏せる最小の長さ(1文字の名前は、ふつうの言葉と区別できない)
MIN_NAME_CHARS = 2


class RewriteError(ValueError):
    """書き直しの答えを読めなかった。"""


def situation(item: ReplyItem) -> str:
    """人が読む場面の説明(学習には使わない)。"""
    said = re.sub(r"\s+", " ", item.user).strip()
    if not said:
        return "エヴァから話しかけた"
    return (
        f"マスター「{said[:SITUATION_CHARS]}{'…' if len(said) > SITUATION_CHARS else ''}」への返事"
    )


def conversation(item: ReplyItem, reply: str) -> list[dict[str, str]]:
    """学習の形の会話(前の会話 → マスターの発言 → 返事)。system は入れない(main_persona と同じ)。"""
    return [
        *item.context,
        {"role": "user", "content": item.user},
        {"role": "assistant", "content": reply},
    ]


def pick_good(
    replies: list[ReplyItem],
    problems: dict[str, list[str]],
    scores: dict[str, dict[str, Any]],
    *,
    min_score: int,
    limit: int,
) -> list[ReplyItem]:
    """よい返事を選ぶ。点の高い順に、言い回しの似たものと同じ会話のものを避けて。"""
    ok = [
        r
        for r in replies
        if r.user
        and not r.corrected
        and not problems.get(r.message_id)
        and int(scores.get(r.message_id, {}).get("score", 0)) >= min_score
    ]
    ok.sort(key=lambda r: (-int(scores[r.message_id]["score"]), r.created_at))
    out: list[ReplyItem] = []
    sessions: set[str] = set()
    for r in ok:
        if len(out) >= limit:
            break
        # 口ぐせが固まらないように、似た返事は1つだけ(同じ会話からは、ほかに無ければ)
        if any(is_similar(r.reply, o.reply) for o in out):
            continue
        if r.session_id in sessions and len(ok) > limit:
            continue
        out.append(r)
        sessions.add(r.session_id)
    return out


def pick_rewrite(
    replies: list[ReplyItem],
    problems: dict[str, list[str]],
    scores: dict[str, dict[str, Any]],
    *,
    low: int,
    limit: int,
) -> list[ReplyItem]:
    """書き直す返事を選ぶ。機械の判定に引っかかったもの・審査が低いもの・訂正されたもの。"""
    bad = [
        r
        for r in replies
        if r.user
        and (
            problems.get(r.message_id)
            or int(scores.get(r.message_id, {}).get("score", 5)) <= low
            or r.corrected
        )
        # 空の返事・考えの漏れは書き直しても学びにならない(モデルの不具合のため)
        and not set(problems.get(r.message_id, [])) & {"empty", "think_leak"}
    ]
    return bad[:limit]


def rewrite_messages(
    persona: str | None, notes: list[str], item: ReplyItem, why: str
) -> list[Message]:
    msgs: list[Message] = []
    if persona:
        msgs.append({"role": "system", "content": persona})
    talk = "\n".join(
        f"{'マスター' if m['role'] == 'user' else 'あなた'}: {m['content']}" for m in item.context
    )
    extra = ("\n気をつけること: " + " / ".join(notes)) if notes else ""
    msgs.append(
        {
            "role": "user",
            "content": (
                "(これは会話ではなく、あなたの返事の書き直しの練習です)\n"
                + (f"前の会話:\n{talk}\n" if talk else "")
                + f"マスター: {item.user}\nあなた(前の返事): {item.reply}\n\n"
                + f"前の返事の直したい点: {why}{extra}\n"
                + "あなたの設定どおりの返事に書き直してください。内容は変えすぎないでください。"
                + '\n答えは JSON だけ: {"reply": "書き直した返事"}'
            ),
        }
    )
    return msgs


def parse_rewrite(text: str) -> str:
    data = json_object(text, RewriteError)
    reply = str(data.get("reply") or "").strip() if isinstance(data, dict) else ""
    if not reply:
        raise RewriteError("書き直しが空です")
    return reply


async def rewrite(
    llm: LLMClient,
    model: str | None,
    persona: str | None,
    notes: list[str],
    item: ReplyItem,
    why: str,
    rules: StyleRules | None,
    timeout: float,
) -> str | None:
    """書き直す。機械の判定に合格しなければ None(候補にしない)。"""
    try:
        text = await llm_calls.ask_json(
            llm, rewrite_messages(persona, notes, item, why), model, timeout
        )
        fixed = parse_rewrite(text)
    except (TimeoutError, RewriteError) as e:
        log.info("書き直しを1件飛ばしました(%s)", e)
        return None
    if rules is not None and check_reply(fixed, rules):
        return None
    if is_similar(fixed, item.reply):
        return None  # ほとんど同じなら、書き直した意味がない
    return fixed


# --- 名前を伏せる ---


def known_names(db_path: Path) -> list[str]:
    """記憶にある人の名前(別名も)。長い順(「佐藤花子」を「佐藤」より先に伏せるため)。"""
    with closing(sqlite3.connect(db_path)) as c:
        names = {
            str(r[0])
            for r in c.execute(
                "SELECT label FROM mem_nodes WHERE kind='person' AND status='active' "
                "UNION SELECT a.alias FROM mem_aliases a JOIN mem_nodes n ON n.id=a.node_id "
                "WHERE n.kind='person' AND n.status='active'"
            )
        }
    return sorted((n for n in names if len(n) >= MIN_NAME_CHARS), key=len, reverse=True)


def mask(
    messages: list[dict[str, str]], names: list[str]
) -> tuple[list[dict[str, str]], list[str]]:
    """会話の中の名前を「〇〇」に置き換えた会話と、見つかった名前。マスターの呼び方は伏せない。"""
    found: list[str] = []
    out: list[dict[str, str]] = []
    for m in messages:
        text = m["content"]
        for name in names:
            if name in text:
                text = text.replace(name, MASK)
                if name not in found:
                    found.append(name)
        out.append({**m, "content": text})
    return out, found


# --- 候補の保存・採用・書き出し ---


class CandidateStore:
    """lora_candidates の読み書き。"""

    def __init__(self, db_path: Path) -> None:
        self._path = db_path

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path)) as c, c:
            c.row_factory = sqlite3.Row
            yield c

    def has_message(self, message_id: str) -> bool:
        """同じ返事をもう候補にしたか(止めて続けたとき・次の晩に二重にしない)。"""
        with self._tx() as c:
            r = c.execute(
                "SELECT 1 FROM lora_candidates WHERE message_id=? LIMIT 1", (message_id,)
            ).fetchone()
        return r is not None

    def add(
        self,
        *,
        character_id: str | None,
        run_id: str,
        kind: str,
        item: ReplyItem,
        reply: str,
        rejected: str | None,
        score: float | None,
        reason: str,
        emotion: str,
        now: datetime,
    ) -> str:
        cid = new_id()
        with self._tx() as c:
            c.execute(
                "INSERT INTO lora_candidates(id,character_id,run_id,kind,messages,rejected,"
                "situation,emotion,persona_hash,model,message_id,score,reason,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    cid,
                    character_id,
                    run_id,
                    kind,
                    json.dumps(conversation(item, reply), ensure_ascii=False),
                    rejected,
                    situation(item),
                    emotion,
                    item.persona_hash,
                    item.model,
                    item.message_id,
                    score,
                    reason,
                    to_iso(now),
                ),
            )
        return cid

    def listing(self, status: str | None = "pending", limit: int = 100) -> list[dict[str, Any]]:
        with self._tx() as c:
            rows = c.execute(
                "SELECT * FROM lora_candidates WHERE (? IS NULL OR status=?) "
                "ORDER BY created_at DESC LIMIT ?",
                (status, status, limit),
            ).fetchall()
        return [{**dict(r), "messages": json.loads(r["messages"])} for r in rows]

    def counts(self) -> dict[str, int]:
        with self._tx() as c:
            rows = c.execute("SELECT status, COUNT(*) AS n FROM lora_candidates GROUP BY status")
            return {str(r["status"]): int(r["n"]) for r in rows}

    def decide(
        self,
        candidate_id: str,
        action: str,
        now: datetime,
        messages: list[dict[str, str]] | None = None,
    ) -> bool:
        """採用(accept)か却下(reject)。採用のとき messages を渡せば、直した会話で置き換える。"""
        if action not in ("accept", "reject"):
            raise ValueError("action は accept / reject のどちらかです")
        if messages is not None:
            _check_messages(messages)
        with self._tx() as c:
            r = c.execute(
                "SELECT status FROM lora_candidates WHERE id=?", (candidate_id,)
            ).fetchone()
            if r is None or r["status"] == "exported":
                return False  # 書き出したものは変えない(ファイルと食い違うため)
            if action == "accept" and messages is not None:
                c.execute(
                    "UPDATE lora_candidates SET messages=?, edited=1 WHERE id=?",
                    (json.dumps(messages, ensure_ascii=False), candidate_id),
                )
            c.execute(
                "UPDATE lora_candidates SET status=?, decided_at=? WHERE id=?",
                ("accepted" if action == "accept" else "rejected", to_iso(now), candidate_id),
            )
        return True

    def export(self, out_dir: Path, now: datetime, names: list[str]) -> dict[str, Any]:
        """採用した候補を JSONL に書き出し、exported にする。書き出す物が無ければ path は None。

        names(記憶にある人の名前)は「〇〇」に伏せてから書く。学習データは手元の外
        (学習用の PC やクラウド)へ持ち出すことがあるため、DB の中身はそのままにして
        ファイルにだけ伏せた形を書く。
        """
        rows = self.listing("accepted", limit=10_000)
        if not rows:
            return {"path": None, "count": 0}
        out_dir.mkdir(parents=True, exist_ok=True)
        local = now.astimezone()
        path = out_dir / f"lora_log_{local.strftime('%Y%m%d-%H%M%S')}.jsonl"
        with path.open("w", encoding="utf-8") as f:
            for r in sorted(rows, key=lambda x: x["created_at"]):
                f.write(json.dumps(to_dataset_line(r, names), ensure_ascii=False) + "\n")
        stamp = to_iso(now)
        with self._tx() as c:
            c.executemany(
                "UPDATE lora_candidates SET status='exported', exported_at=? WHERE id=?",
                [(stamp, r["id"]) for r in rows],
            )
        return {"path": str(path), "count": len(rows)}


def to_dataset_line(r: dict[str, Any], names: list[str] | None = None) -> dict[str, Any]:
    """1件を主人格の学習データの形(persona/dataset-guide.md §3)にする。

    source は log(よい返事)/ log-rewrite(書き直し)。書き直しは rejected(元の返事)も付ける
    (DPO などで「悪い例」として使えるように。SFT ではこの欄を無視すればよい)。
    """
    created = str(r["created_at"])[:10]
    messages, _ = mask(r["messages"], names or [])
    # 場面の説明にもマスターの発言の頭が入っているので、同じく伏せる
    situation = mask([{"role": "user", "content": str(r["situation"] or "")}], names or [])[0][0]
    line: dict[str, Any] = {
        "id": f"lg-{created.replace('-', '')}-{str(r['id'])[:6]}",
        "category": "log",
        "situation": situation["content"],
        "emotion": r["emotion"] or "calm",
        "messages": messages,
        "persona_version": (r["persona_hash"] or "")[:12] or "unknown",
        "source": "log" if r["kind"] == "good" else "log-rewrite",
        "created": created,
    }
    if r["kind"] == "rewrite" and r["rejected"]:
        rejected, _ = mask([{"role": "assistant", "content": r["rejected"]}], names or [])
        line["rejected"] = rejected[0]["content"]
    return line


def _check_messages(messages: Any) -> None:
    """画面で直した会話の形を確かめる(役と文だけ、最後はエヴァの返事)。"""
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages は会話の並び(1件以上)です")
    for m in messages:
        if not isinstance(m, dict) or m.get("role") not in ("user", "assistant"):
            raise ValueError("会話の役は user / assistant だけです")
        if not str(m.get("content") or "").strip():
            raise ValueError("空の発言があります")
    if messages[-1]["role"] != "assistant":
        raise ValueError("会話の最後はエヴァの返事にしてください")
