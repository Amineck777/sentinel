"""ツールの登録と実行。実行するたびに tool_calls 表へ記録する(仕様 §6。ADR 0119・0123)。

呼ぶ側(ChatService、振り分け役、あとでモデルのツール呼び出し)は、ツールを直接呼ばずに
ToolRegistry.run を通す。こうしておくと、記録・承認の要否・承認の待ち・汚れの印の付け方が
1か所にまとまる(どの道から呼ばれても、承認を飛ばせない)。
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Protocol

from sentinel_core.db import now_iso
from sentinel_core.tools.approval import ApprovalGate, ApprovalPolicy, Decision
from sentinel_core.tools.base import (
    AskBack,
    PreparedTool,
    Tool,
    ToolContext,
    ToolResult,
    ToolSpec,
    needs_approval,
)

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
        approval_id: str | None = None,
    ) -> str: ...


# 承認の結末 → tool_calls.status(許可されたものは、実行の結果 ok / error になる)
_STATUS_BY_DECISION = {
    Decision.DECLINED: "declined",
    Decision.TIMEOUT: "timeout",
    Decision.SUPERSEDED: "cancelled",
}
# 承認されなかったときに呼んだ側へ返す文(エヴァが結果を伝えるときの材料)
_ERROR_BY_DECISION = {
    Decision.DECLINED: "マスターが取りやめました",
    Decision.TIMEOUT: "承認の待ち時間が過ぎたので取りやめました",
    Decision.SUPERSEDED: "別の承認が来たので取りやめました",
}


class ToolRegistry:
    def __init__(
        self,
        log_store: ToolCallLog | None = None,
        *,
        gate: ApprovalGate | None = None,
        policy: ApprovalPolicy | None = None,
    ) -> None:
        self._tools: dict[str, Tool] = {}
        self._log_store = log_store  # None なら記録しない(テスト・記録の無い使い方)
        # 承認ゲート。None なら承認の要る道具は実行しない(blocked。ゲートの無い使い方・テスト)
        self.gate = gate
        self.policy = policy or ApprovalPolicy(None)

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

        - 承認が要る道具(needs_approval)は、承認ゲートでマスターの答えを待ってから動かす。
          やめて・時間切れなら動かさず、status を declined / timeout / cancelled にする
        - ゲートが無ければ、承認の要る道具は動かさず blocked にする
        - prepare を持つ道具は、承認の前に引数の中身を確定させる(ADR 0133)。確定できなければ
          何もせず、status を missing にして返す(呼んだ側が聞き返す)
        - 外部の文を返したツールなら、ctx に汚れの印を付ける(同じターンの後のツールに効く)
        """
        tool = self._tools.get(tool_id)
        if tool is None:
            return ToolResult(ok=False, error=f"ツール {tool_id} はありません")
        spec = tool.spec
        # 引数を JSON の形に固める(承認のハッシュと実行が、同じ中身を見るように)
        args = json.loads(json.dumps(args, ensure_ascii=False))
        started_at = now_iso()
        t0 = time.monotonic()
        status = "ok"
        approval_id: str | None = None
        if not self.policy.enabled(spec):
            # 歯車でオフにした道具。振り分け役には見せないが、別の道から呼ばれても動かさない
            result = ToolResult(
                ok=False, error="この道具は歯車でオフになっています", status="blocked"
            )
            self._record(spec, args, ctx, result, "blocked", started_at, t0)
            return result
        if isinstance(tool, PreparedTool):
            try:
                args = json.loads(json.dumps(tool.prepare(args), ensure_ascii=False))
            except AskBack as e:  # 何もしていないので、記録には残さない
                return ToolResult(ok=False, status="missing", missing=e.missing)
            except ValueError as e:  # 中身がおかしい(終わりが始まりより前 など)
                result = ToolResult(ok=False, error=str(e), status="error")
                self._record(spec, args, ctx, result, "error", started_at, t0)
                return result
        level = self.policy.level(spec)
        granted = self.gate.session_granted(spec, ctx) if self.gate else False
        if needs_approval(spec, ctx, level, session_granted=granted):
            if self.gate is None:
                result = ToolResult(ok=False, error="承認が必要なツールは、ここでは実行できません")
                status = "blocked"
            else:
                decision, approval_id = await self.gate.request(spec, args, ctx, level=level)
                if decision.approved:
                    t0 = time.monotonic()  # かかった時間には、承認を待った時間を入れない
                    result, status = await self._execute(tool, args, ctx)
                else:
                    result = ToolResult(ok=False, error=_ERROR_BY_DECISION[decision])
                    status = _STATUS_BY_DECISION[decision]
        else:
            result, status = await self._execute(tool, args, ctx)
        result.status = status
        result.args = args
        if result.external:
            ctx.tainted = True
        self._record(spec, args, ctx, result, status, started_at, t0, approval_id)
        return result

    async def _execute(
        self, tool: Tool, args: dict[str, Any], ctx: ToolContext
    ) -> tuple[ToolResult, str]:
        """道具を1回動かす。例外は外へ出さず、失敗の ToolResult にする。"""
        try:
            result = await tool.run(args, ctx)
        except Exception as e:  # ツールの不具合で会話を止めない
            log.exception("ツール %s の実行に失敗しました", tool.spec.id)
            result = ToolResult(ok=False, error=f"{type(e).__name__}: {e}")
        return result, ("ok" if result.ok else "error")

    def _record(
        self,
        spec: ToolSpec,
        args: dict[str, Any],
        ctx: ToolContext,
        result: ToolResult,
        status: str,
        started_at: str,
        t0: float,
        approval_id: str | None = None,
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
                approval_id=approval_id,
            )
        except Exception:  # 記録は無くても会話は続く(観測ログと同じ扱い)
            log.exception("ツールの実行を記録できませんでした")
