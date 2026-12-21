"""手順6「今日の振り返りを書く」(ADR 0129。設計書 論点7・8)。

エヴァが、その日のことを自分の言葉で3行まで書き、エヴァ自身の出来事として記憶に残す。
- 出来事の種類は reflection(session_id も reflection)。思い出しやグラフでは
  ほかの出来事と同じに扱う
- その日の会話の出来事に「同じ日の出来事」の線を張る(グラフで1日をたどれるように)
- 「新しく気づいたこと」が1文あれば、エヴァ自身の事実(推測)として足す。確かさは控えめ
- 翌朝の「一日のはじめ」の声かけで、1回だけ触れてよい(proactive の言葉づくりに渡す)

ADR 0118 では「毎晩の日記」を見送ったが、振り返りの結果として短く作ることにした(2026-12-21)。
記憶の窓に出るので、合わないものはマスターが「忘れる」で消せる。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from sentinel_core.db.values import new_id
from sentinel_core.llm.json_reply import json_object
from sentinel_core.memory import graph
from sentinel_core.memory.longterm.text import is_similar
from sentinel_core.reflection.days import month_day

# 出来事の session_id と kind(会話の出来事と見分けるため)
SESSION_ID = "reflection"
EPISODE_KIND = "reflection"
# 振り返りの出来事の大事さ(会話の出来事の 0.5 より少し低い。毎日できるので)
IMPORTANCE = 0.3
# 気づきの事実の確かさ・大事さ(会話からの推測と同じくらい控えめに)
INSIGHT_CONFIDENCE = 0.6
INSIGHT_IMPORTANCE = 0.3
MAX_INSIGHT_CHARS = 80
MAX_LINES = 3
# 材料に入れる出来事の数(多すぎると小さなモデルが要約しきれない)
MAX_EPISODES = 8

# 書式の飾り(太字・見出し・箇条書きの頭)を落とす。人格の決まり(太字・箇条書きなし)に合わせる
_DECOR = re.compile(r"\*\*|__|^#+\s*|^\s*[-・*]\s*", re.MULTILINE)


class DiaryError(ValueError):
    """LLM の答えから振り返りを読み取れなかった。"""


@dataclass
class Diary:
    text: str
    insight: str


def build_cue(day: date, episodes: list[str], stats: dict[str, Any], notes: list[str]) -> str:
    """振り返りを頼む文(人格の文のあとに user として送る)。"""
    lines = [f"- {e}" for e in episodes[-MAX_EPISODES:]] or ["- (記憶に残る出来事は少なめ)"]
    feel = "、".join(f["kind"] for f in stats.get("feelings") or []) or "特になし"
    extra = ""
    if notes:
        extra = "\n- 明日から気をつけること: " + " / ".join(notes)
    return (
        "(これはマスターとの会話ではありません。夜、あなたが自分のために書く振り返りの記録です)\n"
        f"{month_day(day)}のことを、あなた自身の言葉で振り返ってください。\n"
        "材料:\n"
        + "\n".join(lines)
        + f"\n- マスターと話した回数: {stats.get('user_messages', 0)}"
        + f"\n- 強く動いた気持ち: {feel}"
        + extra
        + "\n\n次の JSON だけで答えてください。\n"
        '{"diary": "振り返り。3行以内、全部で120字くらいまで。マスターへの呼びかけではなく、'
        '自分の記録として。太字や箇条書きは使わない", '
        '"insight": "マスターか自分について、今日新しく気づいたことを1文。無ければ空の文字"}'
    )


def parse(text: str, max_chars: int) -> Diary:
    """LLM の答えを読む。振り返りが空なら DiaryError。長すぎれば行と文字で切る。"""
    data = json_object(text, DiaryError)
    if not isinstance(data, dict):
        raise DiaryError("JSON の形が違います")
    body = _DECOR.sub("", str(data.get("diary") or "")).strip()
    if not body:
        raise DiaryError("振り返りが空です")
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()][:MAX_LINES]
    body = "\n".join(lines)
    if len(body) > max_chars:
        cut = body[:max_chars]
        # 文の切れ目で切る(途中で切れた文を残さない)
        end = max(cut.rfind("。"), cut.rfind("\n"))
        body = cut[: end + 1] if end > max_chars // 2 else cut
    insight = _DECOR.sub("", str(data.get("insight") or "")).strip()[:MAX_INSIGHT_CHARS]
    return Diary(body.strip(), insight)


def save(
    db_path: Path,
    *,
    character_id: str,
    day: date,
    diary: Diary,
    started_at: str,
    ended_at: str,
    episode_ids: list[str],
    model: str | None,
    now: str,
) -> dict[str, Any]:
    """振り返りを出来事として書き、その日の出来事へ線を張る。気づきがあれば事実として足す。

    1回の操作(まとめて取り消せる単位)は actor=reflection。記憶の窓の「変更の記録」に
    「夜の振り返り」として出る。戻り値は {"episode_id", "insight_id"}。
    """
    eid = new_id()
    summary = f"{month_day(day)}の振り返り: {diary.text}"
    batch = graph.Batch("reflection", f"夜の振り返り({month_day(day)})")
    insight_id: str | None = None
    with graph.connect(db_path) as c:
        with graph.tracked(c, batch, "create", "episode", eid):
            c.execute(
                "INSERT INTO episodes(id, character_id, session_id, started_at, ended_at, summary,"
                " importance, source_message_ids, extractor_model, created_at, kind) "
                "VALUES(?,?,?,?,?,?,?,'[]',?,?,?)",
                (
                    eid,
                    character_id,
                    SESSION_ID,
                    started_at,
                    ended_at,
                    summary,
                    IMPORTANCE,
                    model,
                    now,
                    EPISODE_KIND,
                ),
            )
        graph.index_text(c, "episode", eid, summary)
        graph.link_precedes(c, batch, eid)
        for other in episode_ids:
            graph.link_mentions(c, batch, eid, other, "同じ日の出来事")
        if diary.insight:
            insight_id = _save_insight(c, batch, character_id, diary.insight, model, now)
    return {"episode_id": eid, "insight_id": insight_id}


def _save_insight(
    c: Any,
    batch: graph.Batch,
    character_id: str,
    content: str,
    model: str | None,
    now: str,
) -> str | None:
    """気づきを、エヴァ自身の事実(subject=self・推測)として足す。似たものがあれば足さない。

    列の並びは記憶づくり(memory/longterm/saving.py の _write_fact)と同じ。
    記憶づくりの中身は変えない(記憶の調整は別の作業。ADR 0129 の境目)ので、ここで書く。
    """
    known = [
        str(r["content"])
        for r in c.execute(
            "SELECT content FROM facts WHERE status='active' AND subject='self' "
            "AND source_character_id=?",
            (character_id,),
        )
    ]
    if any(is_similar(k, content) for k in known):
        return None
    fid = new_id()
    with graph.tracked(c, batch, "create", "fact", fid):
        c.execute(
            "INSERT INTO facts(id,category,content,kind,confidence,importance,expires_at,"
            "source_message_ids,source_character_id,extractor_model,created_at,updated_at,"
            "valid_from,subject) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                fid,
                "other",
                content,
                "inference",
                INSIGHT_CONFIDENCE,
                INSIGHT_IMPORTANCE,
                None,
                json.dumps([]),
                character_id,
                model,
                now,
                now,
                None,
                "self",
            ),
        )
    graph.index_text(c, "fact", fid, content)
    return fid


def last_diary(db_path: Path, character_id: str | None, since: str) -> str | None:
    """since より後に書いた、いちばん新しい振り返りの文(翌朝の声かけの材料)。"""
    with graph.connect(db_path) as c:
        r = c.execute(
            "SELECT summary FROM episodes WHERE character_id IS ? AND kind=? AND status='active' "
            "AND created_at >= ? ORDER BY created_at DESC LIMIT 1",
            (character_id, EPISODE_KIND, since),
        ).fetchone()
    if r is None:
        return None
    text = str(r["summary"])
    return text.split(": ", 1)[1] if ": " in text else text
