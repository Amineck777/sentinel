"""内蔵ツール web.search_web(検索)と web.fetch_page(ページを読む)。ADR 0119。

どちらも「読むだけ」(Risk.READ)で承認は要らないが、外部の文を返すので、
結果には external=True を付ける(呼んだターンに汚れの印が付く。tools/registry.py)。

返す data の形(会話への組み込みはこの形だけを使う):
    {"query": 検索語 or None,
     "sources": [{"n": 出典番号(1から), "title", "url", "domain", "published", "text"}]}
text は掃除と切り詰めが済んだ文。LLM に渡すのはこれだけ。
"""

from __future__ import annotations

import asyncio
import re
from typing import Any
from urllib.parse import urlsplit

from sentinel_core.tools.base import Risk, ToolContext, ToolResult, ToolSpec
from sentinel_core.tools.web.fetch import FetchedPage, FetchError, SafeFetcher
from sentinel_core.tools.web.providers import SearchError, SearchHit, SearchProvider
from sentinel_core.tools.web.query import scrub_query
from sentinel_core.tools.web.sanitize import clean_text, truncate

SEARCH_SPEC = ToolSpec(
    id="web.search_web",
    description=(
        "インターネットを検索し、上位の結果の要点を返す。"
        "ニュース・天気・値段・新しい出来事など、今の情報が要るときに使う。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "検索語(短い言葉の並び)"},
        },
        "required": ["query"],
        "additionalProperties": False,
    },
    risk=Risk.READ,
    network=True,
)

FETCH_SPEC = ToolSpec(
    id="web.fetch_page",
    description="指定された URL のページを読み、本文を返す。マスターが URL を渡したときに使う。",
    parameters={
        "type": "object",
        "properties": {"url": {"type": "string", "description": "http / https の URL"}},
        "required": ["url"],
        "additionalProperties": False,
    },
    risk=Risk.READ,
    network=True,
)


def _domain(url: str) -> str:
    host = urlsplit(url).hostname or ""
    return host.removeprefix("www.")


def main_text(text: str) -> str:
    """ページの本文らしい行だけを残す(メニュー・パンくずなどの短い行を落とす)。

    20 文字以上の行か、句点で終わる行を本文とみなす。
    短くても数字を含む行は残す: 天気の表(「最高 12℃」)・値段・試合の点数など、
    答えそのものは短いセルに入っていることが多い(2026-12-01 Windows 実機で、
    天気のページから気温が消えて答えられなかった)。何も残らなければ元の文を返す。
    """
    lines = [
        ln
        for ln in text.split("\n")
        if len(ln) >= 20 or ln.endswith(("。", ".", "!", "?")) or _DIGIT.search(ln)
    ]
    return "\n".join(lines) if lines else text


_DIGIT = re.compile(r"[0-9０-９]")
# 検索語を言葉に分けるときの区切り(空白・記号と、助詞の「の」「を」)。
# 「は」「が」なども助詞だが、言葉の中にもよく出る(「はやぶさ」)ので切らない
_TERM_SPLIT = re.compile(r"[\s、。,.!?!?「」()()・/]+|(?<=\S)[のを](?=\S)")


def query_bigrams(query: str) -> set[str]:
    """検索語から「2文字の並び」を作る(ページのどこに答えがあるかを探す手がかり)。

    日本語は単語の区切りが無く、「東京都新橋」で探すと「新橋」だけの行に当たらない。
    2文字ずつに分けておけば「新橋」「気温」のような部分でも当たる。助詞と記号は先に外す。
    """
    grams: set[str] = set()
    for term in _TERM_SPLIT.split(query):
        term = (term or "").strip().lower()
        grams.update(term[i : i + 2] for i in range(len(term) - 1))
    return grams


def focus(text: str, query: str | None, limit: int) -> str:
    """長い本文から、検索語にいちばん関係がありそうな一続きの部分を limit 文字ぶん選ぶ。

    ページの頭はお知らせや別の記事のことが多く、頭から切ると答えが落ちる。
    text は main_text を通す前の文を渡す(「晴れ」「新橋の天気」のような短い行も表の一部なので
    落とさない)。検索語の手がかりが1つも無いときだけ、main_text で本文らしい行を頭から使う。
    行ごとに「検索語の2文字の並びがいくつ入っているか」と「数字があるか」で点を付け、
    limit 文字に収まる連続した行のうち、点の合計がいちばん高いところを返す
    (表の行は前後とつながっているので、飛び飛びに拾わず一続きで取る)。
    """
    if not query:
        return truncate(main_text(text), limit)
    if len(text) <= limit:
        return text
    grams = query_bigrams(query)
    lines = text.split("\n")
    scores = [
        sum(1 for g in grams if g in ln.lower()) * 2 + (1 if _DIGIT.search(ln) else 0)
        for ln in lines
    ]
    best_start, best_score = 0, -1
    for start in range(len(lines)):
        if scores[start] == 0:
            continue  # 関係の無い行から始めない(窓のむだ遣い)
        total, used, end = 0, 0, start
        while end < len(lines) and used + len(lines[end]) + 1 <= limit:
            total += scores[end]
            used += len(lines[end]) + 1
            end += 1
        if total > best_score:
            best_start, best_score = start, total
    if best_score <= 0:
        return truncate(main_text(text), limit)  # 手がかりが無ければ、本文らしい行を頭から
    return truncate("\n".join(lines[best_start:]), limit)


def _source(n: int, title: str, url: str, published: str | None, text: str) -> dict[str, Any]:
    return {
        "n": n,
        "title": truncate(clean_text(title), 120) or _domain(url),
        "url": url,
        "domain": _domain(url),
        "published": published,
        "text": text,
    }


def _summary(
    query: str | None, engine: str | None, sources: list[dict[str, Any]]
) -> dict[str, Any]:
    """記録(tool_calls.result)に残す要約。使った抜粋は残し、ページの全文は残さない。"""
    return {
        "query": query,
        "engine": engine,
        "sources": [
            {k: s[k] for k in ("n", "title", "url", "published", "text", "fetched") if k in s}
            for s in sources
        ],
    }


class WebSearchTool:
    """検索して、上位 max_results 件の抜粋と、上位 fetch_pages 件の本文の抜粋を返す。"""

    def __init__(
        self,
        provider: SearchProvider,
        fetcher: SafeFetcher,
        *,
        max_results: int = 5,
        fetch_pages: int = 2,
        snippet_chars: int = 600,
    ) -> None:
        self._provider = provider
        self._fetcher = fetcher
        self._max_results = max_results
        self._fetch_pages = fetch_pages
        self._snippet_chars = snippet_chars

    @property
    def spec(self) -> ToolSpec:
        return SEARCH_SPEC

    @property
    def provider(self) -> SearchProvider:
        return self._provider

    def replace_provider(self, provider: SearchProvider) -> SearchProvider:
        """検索エンジンを差し替える(画面でエンジンやキーを変えたとき)。前のエンジンを返す。"""
        old, self._provider = self._provider, provider
        return old

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        query = scrub_query(str(args.get("query") or ""))
        if not query:
            return ToolResult(ok=False, error="検索語が空です", summary={"query": query})
        try:
            hits = await self._provider.search(query, self._max_results)
        except SearchError as e:
            return ToolResult(
                ok=False, error=str(e), summary={"query": query, "engine": self._provider.name}
            )
        hits = hits[: self._max_results]
        pages = await self._fetch_top(hits)
        sources = []
        for i, hit in enumerate(hits):
            page = pages.get(i)
            text = self._text_for(hit, page, query)
            title = hit.title or (page.title if page else "")
            src = _source(i + 1, title, hit.url, hit.published, text)
            if page is not None:
                src["url"] = page.final_url  # 転送をたどった先を出典にする
                src["domain"] = _domain(page.final_url)
            src["fetched"] = page is not None
            sources.append(src)
        return ToolResult(
            ok=True,
            data={"query": query, "sources": sources},
            summary=_summary(query, self._provider.name, sources),
            external=True,  # 検索結果は外部の文。ターンに汚れの印を付ける
        )

    async def _fetch_top(self, hits: list[SearchHit]) -> dict[int, FetchedPage]:
        """上位 fetch_pages 件の本文を並行して取りに行く。失敗したものは抜粋だけで使う。

        エンジンが本文の抜粋まで返した当たり(Tavily)も取りに行く。Tavily の抜粋は
        前に保存した文で、天気の週間予報が「9月23日から」のように古いままのことがあった
        (2026-12-01 Windows 実機)。今読んだ本文があれば、そちらを使う。
        """
        targets = list(range(min(self._fetch_pages, len(hits))))
        if not targets:
            return {}
        results = await asyncio.gather(
            *(self._fetcher.fetch(hits[i].url) for i in targets), return_exceptions=True
        )
        pages: dict[int, FetchedPage] = {}
        for i, r in zip(targets, results, strict=True):
            if isinstance(r, FetchedPage) and r.text:
                pages[i] = r
            # FetchError などは握りつぶす(検索の抜粋だけでも答えられる)
        return pages

    def _text_for(self, hit: SearchHit, page: FetchedPage | None, query: str) -> str:
        """LLM に渡す文。掃除して snippet_chars 文字に収める。

        本文を読めたページは、今読んだ本文のうち検索語に関係する部分(focus)だけを使う。
        検索の抜粋は検索サイトが前に保存した文で、日付や数字が古いことがある。
        前は抜粋を先頭に置いていたが、古い週間予報が先に読まれて答えが古くなったので
        (2026-12-01)、本文が読めたときは抜粋を混ぜない。
        本文を読んでいない当たりは、エンジンの本文抜粋(Tavily)か検索の抜粋だけ。
        """
        snippet = clean_text(hit.snippet)
        if page is not None:
            body = focus(page.text, query, self._snippet_chars)
            if body.strip():
                if snippet and _DIGIT.search(snippet) and not _DIGIT.search(body):
                    # 本文に数字が1つも無い(画面の表を後から JavaScript で描くページなど)ときは、
                    # 数字の入った抜粋を後ろに足す。古いかもしれないが、何も無いよりは手がかりになる
                    tail = truncate(snippet, self._snippet_chars // 3)
                    room = self._snippet_chars - len(tail) - 1
                    return truncate(body, room) + "\n" + tail
                return truncate(body, self._snippet_chars)
            # 本文から何も取れなかったときだけ、抜粋で補う
        if hit.content:
            return focus(clean_text(hit.content), query, self._snippet_chars)
        return truncate(snippet, self._snippet_chars)


class FetchPageTool:
    """マスターが渡した URL のページを読む。検索より長く(page_chars まで)本文を渡す。"""

    def __init__(self, fetcher: SafeFetcher, *, page_chars: int = 3000) -> None:
        self._fetcher = fetcher
        self._page_chars = page_chars

    @property
    def spec(self) -> ToolSpec:
        return FETCH_SPEC

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        url = str(args.get("url") or "").strip()
        try:
            page = await self._fetcher.fetch(url)
        except FetchError as e:
            return ToolResult(ok=False, error=str(e), summary={"url": url})
        text = truncate(main_text(page.text), self._page_chars)
        src = _source(1, page.title, page.final_url, None, text)
        src["fetched"] = True
        return ToolResult(
            ok=True,
            data={"query": None, "sources": [src]},
            summary=_summary(None, None, [src]),
            external=True,
        )
