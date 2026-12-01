"""検索エンジンの差し替え口(ADR 0119)。声の TTS(tts/factory.py)と同じ作り。

search.engine の値:
  - "ddgs"   … DuckDuckGo などの検索ページを読む ddgs ライブラリ(キー不要・既定)。
               非公式なので、サイト側の変更や回数制限で失敗することがある
  - "tavily" … Tavily の検索 API(無料で月1,000回・キーが要る)。本文の抜粋まで返す
新しいエンジン(Brave・SearXNG など)は make_provider に足す。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

log = logging.getLogger("sentinel.search")

TAVILY_ENDPOINT = "https://api.tavily.com/search"
# 使った回数(クレジット)を返す Tavily の API。数えるだけでクレジットは減らない
TAVILY_USAGE_ENDPOINT = "https://api.tavily.com/usage"


class SearchError(Exception):
    """検索できなかった(回数制限・キー違い・通信の失敗など)。文は記録と知らせに使う。"""


@dataclass(frozen=True)
class SearchHit:
    """検索の当たり1件。snippet はエンジンが返した短い抜粋(掃除前)。"""

    title: str
    url: str
    snippet: str
    # 記事の日付(エンジンが返したときだけ。ISO 8601 の文字列のまま)
    published: str | None = None
    # エンジンが本文の抜粋まで返したとき(Tavily)。あればページを取りに行かずに使える
    content: str | None = None


class SearchProvider(Protocol):
    name: str

    async def search(self, query: str, max_results: int) -> list[SearchHit]: ...

    async def aclose(self) -> None: ...


# ddgs に使わせる検索サイト(並びは ddgs が優先度で決め直す)。
# 既定の "auto" は百科事典(wikipedia・grokipedia)を必ず先に引く。
# wikipedia は「いちばん近い記事を1件」だけあいまいに探すので、
# 「東京 天気」が「東京電機大学」になるなど、ふつうの調べものでは外れが先頭に来る。
# そのためウェブ検索のサイトだけを名指しする。duckduckgo と yahoo は中身が同じ Bing なので、
# 片方が当たればもう片方は ddgs が飛ばす(止まったときの控え)
DEFAULT_DDGS_BACKEND = "duckduckgo,brave,startpage,yahoo"
# 上の全部が「見つからない」と返したときに、もう1回だけ使う検索サイト。
# 続けて検索すると、検索サイトが一時的に空の結果を返すことがある(2026-12-01 Windows 実機で
# 「グラコロとは」も見つからなかった)。auto は wikipedia などの百科事典も含むので外れも混ざるが、
# 何も無いよりはよい
DEFAULT_DDGS_FALLBACK = "auto"


class DdgsProvider:
    """ddgs ライブラリ(同期)を別スレッドで呼ぶ。キー不要。"""

    name = "ddgs"

    def __init__(
        self,
        *,
        region: str = "jp-jp",
        safesearch: str = "moderate",
        timeout_sec: float = 8,
        backend: str = DEFAULT_DDGS_BACKEND,
        fallback_backend: str = DEFAULT_DDGS_FALLBACK,
    ) -> None:
        self._region = region
        self._safesearch = safesearch
        self._timeout = timeout_sec
        self._backend = backend
        self._fallback = fallback_backend

    def _search_sync(self, query: str, max_results: int) -> list[dict[str, Any]]:
        # 読み込みは使うときだけ(起動を遅くしない・入っていなくてもコアは動く)
        from ddgs import DDGS

        with DDGS(timeout=int(self._timeout)) as ddgs:

            def text(backend: str) -> list[dict[str, Any]]:
                return list(
                    ddgs.text(
                        query,
                        region=self._region,
                        safesearch=self._safesearch,
                        max_results=max_results,
                        backend=backend,
                    )
                )

            try:
                return text(self._backend)
            except Exception as e:
                # 「見つからない」ときだけ、別の検索サイトでもう1回。
                # 時間切れなどはそのまま失敗にする
                if "no results" not in str(e).lower() or not self._fallback:
                    raise
                if self._fallback == self._backend:
                    raise
                log.info("ddgs: %s で見つからず、%s でやり直す", self._backend, self._fallback)
                return text(self._fallback)

    async def search(self, query: str, max_results: int) -> list[SearchHit]:
        try:
            rows = await asyncio.wait_for(
                asyncio.to_thread(self._search_sync, query, max_results),
                # ライブラリ側の打ち切りより少しだけ長く待つ(やり直しの1回ぶんも含める)
                timeout=self._timeout * 2 + 2,
            )
        except TimeoutError as e:
            raise SearchError("検索が時間内に終わりませんでした") from e
        except ImportError as e:
            raise SearchError("ddgs が入っていません(pip install ddgs)") from e
        except Exception as e:  # 回数制限・サイトの変更など、ddgs の例外はまとめて扱う
            # 型の名前だけでは「見つからない」「回数制限」「時間切れ」の区別がつかないので、
            # ddgs の文も短くして残す(tool_calls 表と画面の小さな知らせに出る)
            detail = " ".join(str(e).split())[:120]
            raise SearchError(
                f"検索に失敗しました: {type(e).__name__}" + (f"({detail})" if detail else "")
            ) from e
        hits = []
        for r in rows:
            url = str(r.get("href") or r.get("url") or "")
            if url:
                hits.append(
                    SearchHit(
                        title=str(r.get("title") or ""),
                        url=url,
                        snippet=str(r.get("body") or ""),
                        published=str(r["date"]) if r.get("date") else None,
                    )
                )
        return hits

    async def aclose(self) -> None:
        return None


class TavilyProvider:
    """Tavily の検索 API。基本の検索(1回 = 1 クレジット)で、本文の抜粋も受け取る。"""

    name = "tavily"

    def __init__(
        self,
        api_key: str,
        *,
        timeout_sec: float = 8,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise SearchError("Tavily のキーが設定されていません")
        self._key = api_key
        self._client = httpx.AsyncClient(timeout=timeout_sec, transport=transport)

    async def search(self, query: str, max_results: int) -> list[SearchHit]:
        payload = {
            "query": query,
            "search_depth": "basic",
            "max_results": max_results,
            "include_answer": False,  # 向こうの AI の要約は使わない(エヴァが自分で読む)
        }
        try:
            resp = await self._client.post(
                TAVILY_ENDPOINT,
                json=payload,
                headers={"Authorization": f"Bearer {self._key}"},
            )
        except httpx.HTTPError as e:
            raise SearchError(f"Tavily に接続できませんでした: {type(e).__name__}") from e
        if resp.status_code in (401, 403):
            raise SearchError("Tavily のキーが正しくないようです")
        if resp.status_code in (429, 432):  # 432 は Tavily の「プランの上限」
            raise SearchError("Tavily の回数の上限に達しました")
        if resp.status_code >= 400:
            raise SearchError(f"Tavily がエラーを返しました: HTTP {resp.status_code}")
        try:
            rows = resp.json().get("results") or []
        except ValueError as e:
            raise SearchError("Tavily の応答を読めませんでした") from e
        hits = []
        for r in rows:
            url = str(r.get("url") or "")
            if url:
                content = str(r.get("content") or "")
                hits.append(
                    SearchHit(
                        title=str(r.get("title") or ""),
                        url=url,
                        snippet=content[:300],
                        published=str(r["published_date"]) if r.get("published_date") else None,
                        content=content or None,
                    )
                )
        return hits

    async def aclose(self) -> None:
        await self._client.aclose()


async def tavily_usage(
    api_key: str,
    *,
    timeout_sec: float = 8,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Tavily に「今の請求期間に何回使ったか」を聞く(歯車の「調べもの」に出す)。

    返す形: {"used", "limit", "plan", "key_used", "key_limit"}。
    - used / limit はアカウント(プラン)全体。無料プランなら limit は 1,000
    - key_used / key_limit はこのキーだけ(キーに上限を付けていなければ key_limit は None)
    Tavily の数えは請求期間ごとで、カレンダーの月とずれることがある。
    読めなければ SearchError(画面には理由を出し、このパソコンの記録だけを見せる)。
    """
    try:
        async with httpx.AsyncClient(timeout=timeout_sec, transport=transport) as client:
            resp = await client.get(
                TAVILY_USAGE_ENDPOINT, headers={"Authorization": f"Bearer {api_key}"}
            )
    except httpx.HTTPError as e:
        raise SearchError(f"Tavily に接続できませんでした: {type(e).__name__}") from e
    if resp.status_code in (401, 403):
        raise SearchError("Tavily のキーが正しくないようです")
    if resp.status_code == 429:
        raise SearchError("問い合わせが多すぎます。少し待ってから更新してください")
    if resp.status_code >= 400:
        raise SearchError(f"Tavily がエラーを返しました: HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as e:
        raise SearchError("Tavily の応答を読めませんでした") from e
    key = data.get("key") or {}
    account = data.get("account") or {}

    def num(v: Any) -> int | None:
        return int(v) if isinstance(v, int | float) else None

    return {
        "used": num(account.get("plan_usage")),
        "limit": num(account.get("plan_limit")),
        "plan": account.get("current_plan"),
        "key_used": num(key.get("usage")),
        "key_limit": num(key.get("limit")),
    }


def make_provider(search_cfg: dict[str, Any], tavily_key: str | None = None) -> SearchProvider:
    """設定から検索エンジンを作る。Tavily を選んでいてもキーが無ければ ddgs に戻す。"""
    name = str(search_cfg.get("engine") or "ddgs")
    timeout = float(search_cfg.get("search_timeout_sec") or 8)
    if name == "tavily":
        if tavily_key:
            return TavilyProvider(tavily_key, timeout_sec=timeout)
        log.warning("Tavily のキーが無いので、ddgs で検索します")
    return DdgsProvider(
        region=str(search_cfg.get("region") or "jp-jp"),
        safesearch=str(search_cfg.get("safesearch") or "moderate"),
        timeout_sec=timeout,
        backend=str(search_cfg.get("ddgs_backend") or DEFAULT_DDGS_BACKEND),
        fallback_backend=str(search_cfg.get("ddgs_fallback_backend", DEFAULT_DDGS_FALLBACK) or ""),
    )
