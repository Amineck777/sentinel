"""思い出す: 会話に合う長期記憶を選び、system に足す文にする(ADR 0116 論点3・4)。

1ターンごとに、次の2つを組み合わせる。
1. 固定枠(約300トークン): 画面で「いつも覚えておく」にした事実と、とても大事な事実。
   話題に関係なく毎回入れる(名前や大事な約束を、話題がそれた途端に忘れないように)
2. 想起枠(約700トークン): マスターの今の一言に近い記憶。
   キーワード検索(同じ文字)と意味の検索(埋め込み)の結果を RRF という方法で1つの順位に混ぜる

決まり:
- 出来事は、今のキャラとの出来事だけ(論点5)。汎用モードでは事実だけ
- 期限(expires_at)を過ぎた予定・約束は入れない
- しまった記憶(段階5。長く使っていない・期限切れ)は固定枠に入れず、検索の点を弱める
- 短期記憶(そのまま渡す直近の会話)の中の発言から作った出来事は入れない(同じ話が二重になる)
- 意味の検索に失敗しても(埋め込みモデルが無い・時間切れ)、キーワード検索だけで続ける

記憶のグラフの段階4: 3. 関係をたどる
   検索で見つかった記憶(種)から、関係の線を1段たどった先の記憶も候補にする。
   例: 「機械学習の本を買った」→(発展)→「AI エンジニアを目指す」。
   点 = 種の点 × 線の種類の効き × 線の確かさ。AI の推測の線(まだ確かめていない)は弱く効かせる。
   同じ人・もの(「田中さん」など)に触れている、ほかの記憶へも渡る(その「もの」を経由した1段)
   入れた記憶ごとに、どの枠で・どの種から・どの線を通ったかを trace に残す(参照履歴)
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sentinel_core.db import json_str_list
from sentinel_core.memory.embedder import Embedder, EmbedError
from sentinel_core.memory.graph import ENTITY_KINDS
from sentinel_core.memory.inferrer import KIND_NAME
from sentinel_core.memory.longterm import Link, LongTermStore
from sentinel_core.token_budget import estimate_tokens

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

# --- 関係をたどる(段階4) ---
# 線の種類ごとの効き(0〜1)。たどった先の点 = 種の点 × 効き × 線の確かさ。
# ここに無い線(版の置き換え supersedes など)は通らない
EDGE_FACTOR = {
    "causes": 1.0,
    "part_of": 1.0,
    "develops_into": 1.0,
    "depends_on": 1.0,
    "related_to": 0.8,  # 「同じ話題」は、ほかの関係よりはっきりしない
    "mentions": 0.5,  # 出来事 → その会話で出た事実(逆向きの「事実 → 出来事」は通らない)
    "similar_to": 0.5,  # 意味が近い(意味の検索の結果とほぼ重なるので控えめ)
    # 時間の順(precedes)は通らない。隣の出来事は話題が違うことが多く、関係ない記憶が混ざるため
    # (試しのデータで、たどった先がほぼ全部「時間の順」の隣の出来事になった)
}
# 種にする記憶の数(検索の上位から)。下の方の種からたどると、関係の薄い記憶が混ざりやすい
RELATED_SEEDS = 5
# 同じ人・ものに触れている、ほかの記憶へ渡るときの効き。多くの記憶とつながっている
# 「もの」ほど、1件あたりの効きを弱める(何にでも出てくる名前から、全部を拾わないように)
HUB_FACTOR = 0.5

# 記憶の使い方。人格の文の後ろに、記憶と一緒に付ける
USAGE_RULES = """## 記憶の使い方
- 会話に関係があるときだけ、自然に触れてください。無理に全部の話題に出さないでください
- 「記録によると」「データでは」のような言い方はしないでください。自分の記憶として話してください
- (推測)が付いたものは断定せず、それとなく確かめてください
- 「以前は〜」は前のことです。今のこととして話さないでください(変わったことに触れるのは構いません)
- ここに書かれていないことを、覚えているふりはしないでください"""


@dataclass
class RecallResult:
    block: str | None  # system に足す文(思い出すものが無ければ None)
    ids: list[str] = field(default_factory=list)  # 入れた記憶の ID(観測ログ用)
    debug: dict[str, Any] = field(default_factory=dict)  # 確認用 API で見せる中身
    # 入れた記憶ごとの「なぜ入れたか」(ids と同じ順)。参照履歴(recall_traces)に残す。
    # {item_type, item_id, slot: fixed|search|related, score, seed_id, via_id, edge_type, edge_ids}
    trace: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class RelatedPath:
    """関係をたどって見つけた記憶1件と、そこへの道すじ。"""

    key: tuple[str, str]  # (種類, ID)。種類は fact / episode / entity
    score: float
    seed_id: str  # どの記憶(種)からたどったか
    edge_ids: list[str]  # 通った線(「もの」を経由したときは2本)
    edge_type: str  # 最初に通った線の種類
    via_id: str | None = None  # 経由した「もの」(人物・概念など)


@dataclass
class _Pick:
    """想起枠に入れるものを選ぶ途中の状態。1回の recall の中だけで使う。"""

    today: date
    character_id: str | None
    include_episodes: bool
    fixed_ids: set[str]  # 固定枠に入れた事実(想起枠には入れない)
    max_episodes: int  # 入れる出来事の件数の上限
    exclude: set[str]  # まだ短期記憶にある発言の ID(その会話の出来事は入れない)
    facts: list[dict[str, Any]] = field(default_factory=list)
    own: list[dict[str, Any]] = field(default_factory=list)  # キャラ自身について(subject=self)
    episodes: list[dict[str, Any]] = field(default_factory=list)
    why: dict[str, dict[str, Any]] = field(default_factory=dict)  # 記憶の ID → 道すじ
    used: int = 0  # 使ったトークン
    n_related: int = 0  # 関係をたどって入れた数


# 種類ごとの決まりが返すもの: (枠に数える文, 入れる行, 入れ先の一覧)。入れないなら None
_Entry = tuple[str, dict[str, Any], list[dict[str, Any]]]


def _fact_entry(pick: _Pick, row: dict[str, Any]) -> _Entry | None:
    """事実。固定枠と重ねない、期限切れは入れない、別のキャラ自身のことは入れない。"""
    is_own = row.get("subject") == "self"
    if row["id"] in pick.fixed_ids or _expired(row, pick.today):
        return None
    if is_own and row.get("source_character_id") != pick.character_id:
        return None  # 別のキャラ自身のことは思い出さない
    if len(pick.facts) + len(pick.own) >= MAX_RECALLED_FACTS:
        return None
    return row["content"], row, pick.own if is_own else pick.facts


def _entity_entry(pick: _Pick, row: dict[str, Any]) -> _Entry | None:
    """関係の先の人物・目標など。名前だけを、覚えていることの1行として入れる。"""
    if len(pick.facts) >= MAX_RECALLED_FACTS:
        return None
    text = f"{KIND_NAME.get(row['kind'], row['kind'])}「{row['label']}」"
    return text, {"id": row["id"], "content": text, "kind": "fact"}, pick.facts


def _episode_entry(pick: _Pick, row: dict[str, Any]) -> _Entry | None:
    """出来事。汎用モードでは入れない。まだ短期記憶に入っている会話の出来事も入れない。"""
    if not pick.include_episodes or len(pick.episodes) >= pick.max_episodes:
        return None
    if pick.exclude & set(json_str_list(row["source_message_ids"])):
        return None  # まだ短期記憶に入っている会話の出来事
    return row["summary"], row, pick.episodes


# 記憶の種類 → 入れてよいかの決まり(ここに無い種類は出来事として扱う)
_ENTRY_BY_TYPE: dict[str, Callable[[_Pick, dict[str, Any]], _Entry | None]] = {
    "fact": _fact_entry,
    "entity": _entity_entry,
    "episode": _episode_entry,
}


def _trace(
    key: tuple[str, str],
    score: float,
    path: RelatedPath | None,
    text: str,
    debug: dict[str, Any],
) -> dict[str, Any]:
    """入れた記憶1件の「なぜ入れたか」(参照履歴)。関係をたどったものは道すじも残す。"""
    trace: dict[str, Any] = {
        "item_type": key[0],
        "item_id": key[1],
        "slot": "search",
        "score": round(score, 3),
    }
    if path is not None:
        trace.update(
            slot="related",
            seed_id=path.seed_id,
            via_id=path.via_id,
            edge_type=path.edge_type,
            edge_ids=path.edge_ids,
        )
        debug.setdefault("related", []).append(
            {
                "text": text,
                "score": round(score, 3),
                "edge_type": path.edge_type,
                "via": path.via_id is not None,
            }
        )
    return trace


@dataclass
class _BestPaths:
    """関係をたどって見つけた道のうち、記憶ごとにいちばん点の高いものを残す。"""

    known: set[str]  # 検索や固定枠ですでに入る記憶(足さない)
    min_score: float
    best: dict[tuple[str, str], RelatedPath] = field(default_factory=dict)

    def keep(self, p: RelatedPath) -> None:
        if p.key[1] in self.known or p.score < self.min_score:
            return
        if p.key not in self.best or p.score > self.best[p.key].score:
            self.best[p.key] = p

    def ranked(self) -> list[RelatedPath]:
        return sorted(self.best.values(), key=lambda p: p.score, reverse=True)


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
        follow_relations: bool = True,
        related_max: int = 3,
        related_min_score: float = 0.25,
        inferred_weight: float = 0.5,
        archived_weight: float = 0.5,
        max_episodes: int = MAX_RECALLED_EPISODES,
        keyword_topic_only: bool = False,
    ) -> None:
        self._lt = longterm
        self._embedder = embedder  # None なら意味の検索はしない(キーワードだけ)
        self._fixed_tokens = fixed_tokens
        self._recall_tokens = recall_tokens
        # これより遠い(意味が離れた)記憶は、意味の検索では拾わない。
        # 小さくすると関係の薄い記憶が混ざりにくく、大きくすると言い換えにも届く
        self._max_distance = max_distance
        self._timeout = timeout_sec
        # 関係をたどる(段階4)。たどって足す記憶は related_max 件まで。
        # 点(いちばん良い検索結果を 1 とした値)が related_min_score より低いものは足さない。
        # inferred_weight は、AI の推測の線(まだ確かめていない)の効き。確かめた線は 1
        self._follow = follow_relations and related_max > 0
        self._related_max = related_max
        self._related_min = related_min_score
        self._inferred_weight = inferred_weight
        # しまった記憶(段階5)の検索の点に掛ける数。0 にすると、しまった記憶は思い出さない
        self._archived_weight = archived_weight
        # 想起枠に入れる出来事の件数の上限
        self._max_episodes = max_episodes
        # キーワード検索で、どの話にも出る言葉(「今日は」「しよう」)を使わない
        self._topic_only = keyword_topic_only

    @classmethod
    def from_config(
        cls,
        longterm: LongTermStore,
        embedder: Embedder | None,
        cfg: Mapping[str, Any],
        *,
        timeout_sec: float | None = None,
    ) -> Recaller:
        """設定(memory: の欄)から作る。アプリと思い出しテスト(scripts/recall_test.py)で共通。

        別々に組み立てると、テストだけ違う値で動いて、測った数字が当てにならなくなるため。
        """
        return cls(
            longterm,
            embedder,
            fixed_tokens=int(cfg["fixed_tokens"]),
            recall_tokens=int(cfg["recall_tokens"]),
            max_distance=float(cfg["recall_max_distance"]),
            timeout_sec=timeout_sec if timeout_sec is not None else float(cfg["embed_timeout_sec"]),
            follow_relations=bool(cfg["recall_follow_relations"]),
            related_max=int(cfg["recall_related_max"]),
            related_min_score=float(cfg["recall_related_min_score"]),
            inferred_weight=float(cfg["recall_inferred_weight"]),
            archived_weight=float(cfg["recall_archived_weight"]),
            max_episodes=int(cfg["recall_max_episodes"]),
            keyword_topic_only=bool(cfg["recall_keyword_topic_only"]),
        )

    async def recall(
        self,
        query: str | None,
        character_id: str | None,
        *,
        include_episodes: bool = True,
        exclude_message_ids: Collection[str] = (),
        today: date | None = None,
    ) -> RecallResult:
        """思い出す。query はマスターの今の一言(挨拶なら None)。

        1. 固定枠 → 2. 想起枠の候補(検索と、関係をたどった先)→ 3. 枠に入るだけ選ぶ → 4. 文にする
        """
        today = today or datetime.now().astimezone().date()
        debug: dict[str, Any] = {"query": query, "vector": "off"}
        fixed = self._fixed_slot(today)
        pick = _Pick(
            today=today,
            character_id=character_id,
            include_episodes=include_episodes,
            fixed_ids={f["id"] for f in fixed},
            max_episodes=self._max_episodes,
            exclude=set(exclude_message_ids),
        )
        candidates, paths = await self._candidates(query, pick, debug)
        self._fill(pick, candidates, paths, debug)
        return self._result(fixed, pick, debug)

    def _fixed_slot(self, today: date) -> list[dict[str, Any]]:
        """1. 固定枠: 画面で固定した事実と、とても大事な事実。トークンの上限まで。"""
        fixed: list[dict[str, Any]] = []
        used = 0
        for f in self._lt.active_facts(limit=40):
            if not wants_fixed(f, today):
                continue
            cost = fixed_cost(f)
            if used + cost > self._fixed_tokens:
                break
            fixed.append(f)
            used += cost
        return fixed

    async def _candidates(
        self, query: str | None, pick: _Pick, debug: dict[str, Any]
    ) -> tuple[list[tuple[tuple[str, str], float]], dict[tuple[str, str], RelatedPath]]:
        """2. 想起枠の候補を点の高い順に。関係をたどった先(3.)も、点の順に混ぜる。

        戻り値は (候補, たどった道)。たどった道は、関係をたどって見つけた候補だけにある。
        """
        scored: list[tuple[tuple[str, str], float]] = []
        related: list[RelatedPath] = []
        if query and query.strip():
            scored = await self._search(query, pick.character_id, pick.include_episodes, debug)
            if self._follow:
                related = self._related(
                    scored, pick.character_id, pick.include_episodes, pick.fixed_ids
                )
        elif pick.include_episodes:
            # 探す言葉が無い(起動時の挨拶): そのキャラとの最近の出来事を少しだけ。関係はたどらない
            scored = [
                (("episode", e["id"]), 1.0)
                for e in self._lt.recent_episodes(pick.character_id, GREETING_EPISODES)
            ]
        # 点の高い順(同じ点なら検索の結果が先)。検索の順位は _search で決めた順のまま
        candidates = sorted(
            [*scored, *((p.key, p.score) for p in related)], key=lambda x: x[1], reverse=True
        )
        return candidates, {p.key: p for p in related}

    def _fill(
        self,
        pick: _Pick,
        candidates: list[tuple[tuple[str, str], float]],
        paths: dict[tuple[str, str], RelatedPath],
        debug: dict[str, Any],
    ) -> None:
        """3. 候補を上から見て、種類ごとの決まりと件数・トークンの上限の中で入れる。"""
        rows = self._lt.get_items([k for k, _ in candidates])
        for key, score in candidates:
            row = rows.get(key)
            if row is None or row["status"] != "active":
                continue
            path = paths.get(key)
            if path is not None and pick.n_related >= self._related_max:
                continue
            got = _ENTRY_BY_TYPE.get(key[0], _episode_entry)(pick, row)
            if got is None:
                continue
            text, entry, bucket = got
            cost = estimate_tokens(text) + 8  # 日付などの分を少し足す
            if pick.used + cost > self._recall_tokens:
                continue  # 長すぎる1件は飛ばし、短いものが入る余地を残す
            bucket.append(entry)
            pick.used += cost
            if path is not None:
                pick.n_related += 1
            pick.why[row["id"]] = _trace(key, score, path, text, debug)

    def _result(
        self, fixed: list[dict[str, Any]], pick: _Pick, debug: dict[str, Any]
    ) -> RecallResult:
        """4. 選んだ記憶を文にし、観測ログ用の ID と道すじを添える。"""
        facts, own, episodes = pick.facts, pick.own, pick.episodes
        debug["fixed"] = [f["content"] for f in fixed]
        debug["facts"] = [f["content"] for f in facts]
        debug["self_facts"] = [f["content"] for f in own]
        debug["episodes"] = [e["summary"] for e in episodes]
        # 状況が変わった事実には、1つ前の版を添える(段階6。「前は勉強中だった」と話せるように)
        previous = self._lt.previous_changes(
            [f["id"] for f in fixed + facts if f.get("kind") != "entity" and "valid_to" in f]
        )
        block = format_block(fixed + facts, episodes, pick.today, previous, own)
        ids = [r["id"] for r in fixed + facts + own + episodes]
        traces = [
            pick.why.get(i) or {"item_type": "fact", "item_id": i, "slot": "fixed", "score": None}
            for i in ids
        ]
        return RecallResult(block=block, ids=ids, debug=debug, trace=traces)

    def _related(
        self,
        scored: list[tuple[tuple[str, str], float]],
        character_id: str | None,
        include_episodes: bool,
        skip: set[str],
    ) -> list[RelatedPath]:
        """検索の上位(種)から関係を1段たどった先の記憶。点の高い順。

        - 検索ですでに見つかった記憶・固定枠の記憶は足さない(二重にしない)
        - 出来事は今のキャラとのものだけ(検索と同じ決まり)
        - 同じ記憶へ何本も道があるときは、いちばん点の高い道を残す
        """
        seeds = scored[:RELATED_SEEDS]
        best = _BestPaths(known={k[1] for k, _ in scored} | skip, min_score=self._related_min)
        hubs = self._follow_direct(seeds, character_id, include_episodes, best)
        if hubs:
            self._follow_hubs(hubs, character_id, include_episodes, best)
        return best.ranked()

    def _follow_direct(
        self,
        seeds: list[tuple[tuple[str, str], float]],
        character_id: str | None,
        include_episodes: bool,
        best: _BestPaths,
    ) -> dict[str, list[tuple[str, float, Link]]]:
        """種から線を1本たどる。種が触れている「もの」は、あとで渡るために返す。

        戻り値は {ものの ID: [(種の ID, 種の点, 種 → ものの線)]}。
        """
        links = self._lt.links([k[1] for k, _ in seeds])
        hubs: dict[str, list[tuple[str, float, Link]]] = {}
        for (_, seed_id), seed_score in seeds:
            for link in links.get(seed_id, []):
                strength = self._strength(link)
                if strength <= 0:
                    continue
                if link.type == "mentions" and link.other_kind == "episode":
                    # 事実から、それが出た会話(出来事)へは戻らない。会話はほかの話題も含むので、
                    # 事実1つから会話全体を入れると、関係ない話が混ざる(試しのデータで確かめた)
                    continue
                if link.other_kind in ENTITY_KINDS:
                    if link.type == "mentions":
                        hubs.setdefault(link.other_id, []).append((seed_id, seed_score, link))
                        continue
                    key = ("entity", link.other_id)
                elif self._visible(link, character_id, include_episodes):
                    key = (link.other_kind, link.other_id)
                else:
                    continue
                best.keep(
                    RelatedPath(key, seed_score * strength, seed_id, [link.edge_id], link.type)
                )
        return hubs

    def _follow_hubs(
        self,
        hubs: dict[str, list[tuple[str, float, Link]]],
        character_id: str | None,
        include_episodes: bool,
        best: _BestPaths,
    ) -> None:
        """種が触れている「もの」を経由して、同じものに触れているほかの記憶へ渡る(2本の線)。"""
        hub_links = self._lt.links(list(hubs))
        for hub_id, arrivals in hubs.items():
            outs = [
                x
                for x in hub_links.get(hub_id, [])
                if x.type == "mentions" and x.other_kind in ("fact", "episode")
            ]
            # つながりが多い「もの」ほど弱める(種の分の1本は数えない)
            spread = math.sqrt(max(1, len(outs) - 1))
            for seed_id, seed_score, first in arrivals:
                for out in outs:
                    if out.other_id == seed_id or not self._visible(
                        out, character_id, include_episodes
                    ):
                        continue
                    conf = min(first.confidence, out.confidence)
                    best.keep(
                        RelatedPath(
                            (out.other_kind, out.other_id),
                            seed_score * HUB_FACTOR * conf / spread,
                            seed_id,
                            [first.edge_id, out.edge_id],
                            "mentions",
                            via_id=hub_id,
                        )
                    )

    def _strength(self, link: Link) -> float:
        """線の効き。種類の効き × 確かさ。AI の推測で、まだ確かめていない線はさらに弱める。"""
        factor = EDGE_FACTOR.get(link.type, 0.0)
        if link.origin == "inferred":
            factor *= self._inferred_weight
        return factor * max(0.0, min(1.0, link.confidence))

    @staticmethod
    def _visible(link: Link, character_id: str | None, include_episodes: bool) -> bool:
        """たどった先が、今のキャラが思い出してよい事実・出来事か。"""
        if link.other_kind == "fact":
            return True
        if link.other_kind == "episode":
            return include_episodes and link.other_character_id == character_id
        return False

    async def _search(
        self, query: str, character_id: str | None, include_episodes: bool, debug: dict[str, Any]
    ) -> list[tuple[tuple[str, str], float]]:
        """キーワードと意味の検索を混ぜた順位(良い順の ((種類, ID), 点))。

        点は、いちばん良い記憶を 1 とした割合(関係をたどった先の点と比べられるように)。
        """
        keyword = self._lt.search_keyword(
            query, character_id, limit=20, topic_only=self._topic_only
        )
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
            if row.get("archived_at"):
                # しまった記憶(段階5)は弱める。話題がはっきり合ったときだけ上に来る
                scores[key] *= self._archived_weight
        # 点が 0 のもの(archived_weight = 0 のときのしまった記憶)は入れない
        ranked = sorted((k for k in scores if scores[k] > 0), key=lambda k: scores[k], reverse=True)
        top = scores[ranked[0]] if ranked else 1.0
        return [(k, scores[k] / top) for k in ranked]


def wants_fixed(fact: dict[str, Any], today: date) -> bool:
    """固定枠に入れたい事実か(枠に収まるかは別)。画面で固定したもの・とても大事なもの。"""
    if not (fact["pinned"] or float(fact["importance"]) >= FIXED_IMPORTANCE):
        return False
    # しまった記憶(段階5)は、話題が合ったときだけ思い出す
    return not _expired(fact, today) and not fact.get("archived_at")


def fixed_cost(fact: dict[str, Any]) -> int:
    """固定枠で、この事実が使うトークン数の見積もり。"""
    return estimate_tokens(fact["content"]) + 2


def format_block(
    facts: list[dict[str, Any]],
    episodes: list[dict[str, Any]],
    today: date,
    previous: dict[str, str] | None = None,
    own: list[dict[str, Any]] | None = None,
) -> str | None:
    """思い出した記憶を、人格の文の後ろに足す形にする。何も無ければ None。

    事実に「いつから」があれば(2026年10月から)、状況が変わる前の版があれば
    (以前は「…」)を後ろに付ける(段階6)。
    """
    if not facts and not episodes and not own:
        return None
    sections: list[list[str]] = []
    if facts:
        sections.append(["## マスターについて覚えていること", *_fact_lines(facts, previous or {})])
    if own:
        # キャラ自身について、これまでの会話で分かってきたこと(疑似感情 PR5)。人格の設定が優先
        sections.append(
            [
                "## あなた自身について、これまでの会話で分かってきたこと",
                *(f"- {f['content']}" for f in own),
            ]
        )
    if episodes:
        sections.append(["## 以前の会話で、あったこと", *_episode_lines(episodes, today)])
    lines: list[str] = []
    for section in sections:
        if lines:
            lines.append("")  # 節の間は1行あける
        lines += section
    lines += ["", USAGE_RULES]
    return "\n".join(lines)


def _fact_lines(facts: list[dict[str, Any]], previous: dict[str, str]) -> list[str]:
    """事実の行。推測には印、「いつから」と「以前は」を後ろに付ける。"""
    lines: list[str] = []
    for f in facts:
        mark = "(推測)" if f.get("kind") == "inference" else ""
        notes = []
        if f.get("valid_from"):
            notes.append(f"{when_text(str(f['valid_from']))}から")
        before = previous.get(str(f.get("id")))
        if before:
            notes.append(f"以前は「{_clip(before)}」")
        tail = f"({'。'.join(notes)})" if notes else ""
        lines.append(f"- {mark}{f['content']}{tail}")
    return lines


def _episode_lines(episodes: list[dict[str, Any]], today: date) -> list[str]:
    """出来事の行。古い順に並べると、出来事の流れとして読みやすい。"""
    ordered = sorted(episodes, key=lambda x: str(x.get("ended_at") or ""))
    return [f"- {relative_day(e.get('ended_at'), today)}: {e['summary']}" for e in ordered]


# 「以前は「…」」に添える文の長さの上限(プロンプトの枠を食いすぎないように)
_PREVIOUS_CHARS = 40


def when_text(value: str) -> str:
    """ "2020" / "2020-05" / "2020-05-03" を「2020年」「2020年5月」「2020年5月3日」にする。"""
    parts = value.split("-")
    units = ["年", "月", "日"]
    try:
        return "".join(f"{int(p)}{u}" for p, u in zip(parts, units, strict=False))
    except ValueError:
        return value


def _clip(text: str) -> str:
    return text if len(text) <= _PREVIOUS_CHARS else text[: _PREVIOUS_CHARS - 1] + "…"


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
