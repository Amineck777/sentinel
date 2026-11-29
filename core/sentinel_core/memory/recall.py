"""思い出す: 会話に合う長期記憶を選び、system に足す文にする(ADR 0116 論点3・4)。

1ターンごとに、次の2つを組み合わせる。
1. 固定枠(約300トークン): 画面で「いつも覚えておく」にした事実と、とても大事な事実。
   話題に関係なく毎回入れる(名前や大事な約束を、話題がそれた途端に忘れないように)
2. 想起枠(約700トークン): マスターの今の一言に近い記憶。
   キーワード検索(同じ文字)と意味の検索(埋め込み)の結果を RRF という方法で1つの順位に混ぜる

決まり:
- 出来事は、今のキャラとの出来事だけ(論点5)。汎用モードでは事実だけ
- 期限(expires_at)を過ぎた予定・約束は入れない
- 短期記憶(そのまま渡す直近の会話)の中の発言から作った出来事は入れない(同じ話が二重になる)
- 意味の検索に失敗しても(埋め込みモデルが無い・時間切れ)、キーワード検索だけで続ける
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sentinel_core.memory.budget import estimate_tokens
from sentinel_core.memory.embedder import Embedder, EmbedError
from sentinel_core.memory.longterm import LongTermStore

log = logging.getLogger("sentinel.memory")

# RRF(Reciprocal Rank Fusion)の定数。順位 r の項目に 1/(K + r) 点を与え、2つの検索の点を足す。
# 点の付け方が違う検索(bm25 とコサイン距離)を、値を比べずに順位だけで混ぜられる。60 は定番の値
RRF_K = 60
# 想起枠に入れる件数の上限(トークンの上限より先にこちらで止まることもある)
MAX_RECALLED_FACTS = 8
MAX_RECALLED_EPISODES = 3
# 固定枠に入れる「とても大事な事実」の重要度の下限(画面で固定したものは重要度に関係なく入る)
FIXED_IMPORTANCE = 0.8
# 挨拶のように探す言葉が無いときに入れる、最近の出来事の数
GREETING_EPISODES = 2

# 記憶の使い方。人格の文の後ろに、記憶と一緒に付ける
USAGE_RULES = """## 記憶の使い方
- 会話に関係があるときだけ、自然に触れてください。無理に全部の話題に出さないでください
- 「記録によると」「データでは」のような言い方はしないでください。自分の記憶として話してください
- (推測)が付いたものは断定せず、それとなく確かめてください
- ここに書かれていないことを、覚えているふりはしないでください"""


@dataclass
class RecallResult:
    block: str | None  # system に足す文(思い出すものが無ければ None)
    ids: list[str] = field(default_factory=list)  # 入れた記憶の ID(観測ログ用)
    debug: dict[str, Any] = field(default_factory=dict)  # 確認用 API で見せる中身


class Recaller:
    def __init__(
        self,
        longterm: LongTermStore,
        embedder: Embedder | None,
        *,
        fixed_tokens: int = 300,
        recall_tokens: int = 700,
        max_distance: float = 0.55,
        timeout_sec: float = 3,
    ) -> None:
        self._lt = longterm
        self._embedder = embedder  # None なら意味の検索はしない(キーワードだけ)
        self._fixed_tokens = fixed_tokens
        self._recall_tokens = recall_tokens
        # これより遠い(意味が離れた)記憶は、意味の検索では拾わない。
        # 小さくすると関係の薄い記憶が混ざりにくく、大きくすると言い換えにも届く
        self._max_distance = max_distance
        self._timeout = timeout_sec

    async def recall(
        self,
        query: str | None,
        character_id: str | None,
        *,
        include_episodes: bool = True,
        exclude_message_ids: Collection[str] = (),
        today: date | None = None,
    ) -> RecallResult:
        """思い出す。query はマスターの今の一言(挨拶なら None)。"""
        today = today or datetime.now().astimezone().date()
        debug: dict[str, Any] = {"query": query, "vector": "off"}

        # 1. 固定枠
        fixed: list[dict[str, Any]] = []
        used = 0
        for f in self._lt.active_facts(limit=40):
            if not (f["pinned"] or float(f["importance"]) >= FIXED_IMPORTANCE):
                continue
            if _expired(f, today):
                continue
            cost = estimate_tokens(f["content"]) + 2
            if used + cost > self._fixed_tokens:
                break
            fixed.append(f)
            used += cost
        fixed_ids = {f["id"] for f in fixed}

        # 2. 想起枠
        if query and query.strip():
            ranked = await self._search(query, character_id, include_episodes, debug)
        elif include_episodes:
            # 探す言葉が無い(起動時の挨拶): そのキャラとの最近の出来事を少しだけ
            ranked = [
                ("episode", e["id"])
                for e in self._lt.recent_episodes(character_id, GREETING_EPISODES)
            ]
        else:
            ranked = []
        rows = self._lt.get_items(ranked)
        facts: list[dict[str, Any]] = []
        episodes: list[dict[str, Any]] = []
        used = 0
        exclude = set(exclude_message_ids)
        for key in ranked:
            row = rows.get(key)
            if row is None or row["status"] != "active":
                continue
            if key[0] == "fact":
                if row["id"] in fixed_ids or _expired(row, today):
                    continue
                if len(facts) >= MAX_RECALLED_FACTS:
                    continue
                text = row["content"]
            else:
                if not include_episodes or len(episodes) >= MAX_RECALLED_EPISODES:
                    continue
                if exclude & set(_json_list(row["source_message_ids"])):
                    continue  # まだ短期記憶に入っている会話の出来事
                text = row["summary"]
            cost = estimate_tokens(text) + 8  # 日付などの分を少し足す
            if used + cost > self._recall_tokens:
                continue  # 長すぎる1件は飛ばし、短いものが入る余地を残す
            (facts if key[0] == "fact" else episodes).append(row)
            used += cost

        debug["fixed"] = [f["content"] for f in fixed]
        debug["facts"] = [f["content"] for f in facts]
        debug["episodes"] = [e["summary"] for e in episodes]
        block = format_block(fixed + facts, episodes, today)
        ids = [r["id"] for r in fixed + facts + episodes]
        return RecallResult(block=block, ids=ids, debug=debug)

    async def _search(
        self, query: str, character_id: str | None, include_episodes: bool, debug: dict[str, Any]
    ) -> list[tuple[str, str]]:
        """キーワードと意味の検索を混ぜた順位(良い順の (種類, ID))。"""
        keyword = self._lt.search_keyword(query, character_id, limit=20)
        if not include_episodes:
            keyword = [h for h in keyword if h.item_type == "fact"]
        vector = []
        if self._embedder is not None:
            try:
                [qvec] = await self._embedder.embed([query], query=True, timeout=self._timeout)
                vector = self._lt.search_vector(
                    qvec,
                    self._embedder.model,
                    character_id,
                    limit=20,
                    max_distance=self._max_distance,
                    episodes=include_episodes,
                )
                debug["vector"] = "on"
            except EmbedError as e:
                # 会話は止めない。キーワードだけで思い出す
                log.warning("意味の検索を使えません(キーワード検索だけで続けます): %s", e)
                debug["vector"] = f"error: {e}"
        debug["keyword_hits"] = [{"text": h.text, "bm25": round(h.score, 3)} for h in keyword]
        debug["vector_hits"] = [{"text": h.text, "distance": round(h.score, 3)} for h in vector]

        scores: dict[tuple[str, str], float] = {}
        for hits in (keyword, vector):
            for rank, h in enumerate(hits, start=1):
                key = (h.item_type, h.item_id)
                scores[key] = scores.get(key, 0.0) + 1.0 / (RRF_K + rank)
        # 同じくらいの点なら、大事な記憶・最近の記憶を先に
        # (重要度で最大 1.5 倍、新しさで最大 1.3 倍。新しさの効きは約1か月で 1/e に弱まる)
        rows = self._lt.get_items(list(scores))
        now = datetime.now(UTC)
        for key, row in rows.items():
            stamp = row.get("updated_at") or row.get("ended_at")
            days = _days_since(stamp, now)
            scores[key] *= (1.0 + 0.5 * float(row.get("importance") or 0)) * (
                1.0 + 0.3 * math.exp(-days / 30)
            )
        return sorted(scores, key=lambda k: scores[k], reverse=True)


def format_block(
    facts: list[dict[str, Any]], episodes: list[dict[str, Any]], today: date
) -> str | None:
    """思い出した記憶を、人格の文の後ろに足す形にする。何も無ければ None。"""
    if not facts and not episodes:
        return None
    lines: list[str] = []
    if facts:
        lines.append("## マスターについて覚えていること")
        for f in facts:
            mark = "(推測)" if f.get("kind") == "inference" else ""
            lines.append(f"- {mark}{f['content']}")
    if episodes:
        if lines:
            lines.append("")
        lines.append("## 以前の会話で、あったこと")
        # 古い順に並べると、出来事の流れとして読みやすい
        for e in sorted(episodes, key=lambda x: str(x.get("ended_at") or "")):
            lines.append(f"- {relative_day(e.get('ended_at'), today)}: {e['summary']}")
    lines += ["", USAGE_RULES]
    return "\n".join(lines)


def relative_day(stamp: str | None, today: date) -> str:
    """DB の UTC 時刻を、利用者の PC の日付で「今日」「昨日」「3日前(11月26日)」にする。"""
    try:
        t = datetime.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return "以前"
    d = t.astimezone().date()
    days = (today - d).days
    if days <= 0:
        return "今日"
    if days == 1:
        return "昨日"
    return f"{days}日前({d.month}月{d.day}日)"


def _days_since(stamp: Any, now: datetime) -> float:
    """DB の UTC 時刻から今までの日数。読めなければ「とても古い」扱い。"""
    try:
        t = datetime.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return 3650.0
    return max(0.0, (now - t).total_seconds() / 86400)


def _expired(fact: dict[str, Any], today: date) -> bool:
    exp = fact.get("expires_at")
    if not exp:
        return False
    try:
        return date.fromisoformat(str(exp)) < today
    except ValueError:
        return False


def _json_list(value: Any) -> list[str]:
    try:
        data = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return [str(x) for x in data] if isinstance(data, list) else []
