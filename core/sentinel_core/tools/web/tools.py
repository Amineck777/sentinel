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

    20 文字以上の行か、句点で終わる行を本文とみなす。何も残らなければ元の文を返す。
    """
    lines = [ln for ln in text.split("\n") if len(ln) >= 20 or ln.endswith(("。", ".", "!", "?"))]
    return "\n".join(lines) if lines else text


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
            text = self._text_for(hit, page)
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

        エンジンが本文の抜粋まで返した当たり(Tavily)は取りに行かない。
        """
        targets = [i for i, h in enumerate(hits[: self._fetch_pages]) if not h.content]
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

    def _text_for(self, hit: SearchHit, page: FetchedPage | None) -> str:
        """LLM に渡す文: 本文 > エンジンの本文抜粋 > 検索の抜粋 の順に使い、掃除して切る。"""
        if page is not None:
            raw = main_text(page.text)
        elif hit.content:
            raw = clean_text(hit.content)
        else:
            raw = clean_text(hit.snippet)
        return truncate(raw, self._snippet_chars)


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
