"""ツールの登録の組み立て(app.py から呼ぶ)。設定の search: を読んで内蔵ツールを並べる。"""

from __future__ import annotations

from typing import Any

from sentinel_core.tools.approval import ApprovalGate, ApprovalPolicy
from sentinel_core.tools.registry import ToolCallLog, ToolRegistry
from sentinel_core.tools.web.fetch import SafeFetcher
from sentinel_core.tools.web.providers import SearchProvider, make_provider
from sentinel_core.tools.web.tools import FetchPageTool, WebSearchTool


def build_registry(
    search_cfg: dict[str, Any],
    log_store: ToolCallLog | None,
    *,
    tavily_key: str | None = None,
    provider: SearchProvider | None = None,
    fetcher: SafeFetcher | None = None,
    gate: ApprovalGate | None = None,
    policy: ApprovalPolicy | None = None,
) -> ToolRegistry:
    """検索(web.search_web)とページ取得(web.fetch_page)を登録した ToolRegistry を作る。

    provider / fetcher はテストで差し替えるため。渡さなければ設定から作る。
    gate / policy は承認ゲートと道具ごとの段階(ADR 0123)。gate が無ければ承認の要る道具は動かない。
    検索のモードが off でも登録はする(使うかどうかは会話の側が決める)。
    """
    fetcher = fetcher or SafeFetcher(
        timeout_sec=float(search_cfg.get("fetch_timeout_sec") or 5),
        max_bytes=int(search_cfg.get("fetch_max_bytes") or 1_000_000),
    )
    provider = provider or make_provider(search_cfg, tavily_key)
    registry = ToolRegistry(log_store, gate=gate, policy=policy)
    registry.register(
        WebSearchTool(
            provider,
            fetcher,
            max_results=int(search_cfg.get("max_results") or 5),
            fetch_pages=int(search_cfg.get("fetch_pages") or 0),
            snippet_chars=int(search_cfg.get("snippet_chars") or 600),
        )
    )
    registry.register(FetchPageTool(fetcher, page_chars=int(search_cfg.get("page_chars") or 3000)))
    return registry
