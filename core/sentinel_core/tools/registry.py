"""ツールの登録と実行。実行するたびに tool_calls 表へ記録する(仕様 §6。ADR 0119)。

呼ぶ側(今は ChatService、あとでモデルのツール呼び出し)は、ツールを直接呼ばずに
ToolRegistry.run を通す。こうしておくと、記録・承認の要否・汚れの印の付け方が1か所にまとまる。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Protocol

from sentinel_core.db import now_iso
from sentinel_core.tools.base import Tool, ToolContext, ToolResult, ToolSpec, needs_approval

log = logging.getLogger("sentinel.tools")


class ToolCallLog(Protocol):
    """実行の記録先(db/store.py の Store が満たす)。テストでは差し替えられる。"""

    def add_tool_call(
        self,
        *,
        session_id: str | None,
        message_id: str | None,
        tool_id: str,
        arguments: dict[str, Any],
        result: dict[str, Any],
        risk: str,
        status: str,
        error: str | None,
        tainted: bool,
        started_at: str,
        duration_ms: int,
    ) -> str: ...


class ToolRegistry:
    def __init__(self, log_store: ToolCallLog | None = None) -> None:
        self._tools: dict[str, Tool] = {}
        self._log_store = log_store  # None なら記録しない(テスト・記録の無い使い方)

    def register(self, tool: Tool) -> None:
        tool_id = tool.spec.id
        if tool_id in self._tools:
            raise ValueError(f"ツール {tool_id} は登録済みです")
        self._tools[tool_id] = tool

    def get(self, tool_id: str) -> Tool | None:
        return self._tools.get(tool_id)

    def specs(self) -> list[ToolSpec]:
        """登録してあるツールの宣言(GET /v1/tools やモデルに見せる一覧の元)。"""
        return [t.spec for t in self._tools.values()]

    async def run(self, tool_id: str, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        """ツールを1回実行して記録する。例外は外へ出さず、失敗の ToolResult にして返す。

        - 承認が要るツールは、承認ゲートができるまでは実行せず blocked にする
        - 外部の文を返したツールなら、ctx に汚れの印を付ける(同じターンの後のツールに効く)
        """
        tool = self._tools.get(tool_id)
        if tool is None:
            return ToolResult(ok=False, error=f"ツール {tool_id} はありません")
        spec = tool.spec
        started_at = now_iso()
        t0 = time.monotonic()
        status = "ok"
        if needs_approval(spec, ctx):
            # 承認ゲート(ロードマップの「ツール呼び出し + 承認ゲート」)ができるまでは止める
            result = ToolResult(ok=False, error="承認が必要なツールは、まだ実行できません")
            status = "blocked"
        else:
            try:
                result = await tool.run(args, ctx)
            except Exception as e:  # ツールの不具合で会話を止めない
                log.exception("ツール %s の実行に失敗しました", tool_id)
                result = ToolResult(ok=False, error=f"{type(e).__name__}: {e}")
            if not result.ok:
                status = "error"
        if result.external:
            ctx.tainted = True
        self._record(spec, args, ctx, result, status, started_at, t0)
        return result

    def _record(
        self,
        spec: ToolSpec,
        args: dict[str, Any],
        ctx: ToolContext,
        result: ToolResult,
        status: str,
        started_at: str,
        t0: float,
    ) -> None:
        if self._log_store is None:
            return
        try:
            self._log_store.add_tool_call(
                session_id=ctx.session_id,
                message_id=ctx.message_id,
                tool_id=spec.id,
                arguments=args,
                result=result.summary,
                risk=str(spec.risk),
                status=status,
                error=result.error,
                tainted=ctx.tainted,
                started_at=started_at,
                duration_ms=int((time.monotonic() - t0) * 1000),
            )
        except Exception:  # 記録は無くても会話は続く(観測ログと同じ扱い)
            log.exception("ツールの実行を記録できませんでした")
