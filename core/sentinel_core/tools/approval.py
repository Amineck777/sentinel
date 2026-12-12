"""承認ゲート(ADR 0123。仕様 §3.3 の human_approval)。

書き換える・消す・外へ送る道具を実行する前に、マスターに許可を聞いて待つ係。
ToolRegistry.run が needs_approval() で「要る」と決めたときだけ呼ぶ。

流れ:
1. request() で待ちを1件作り、画面へ `approval_required` を知らせる
2. 画面のボタン(または PR2 で足すチャットの「はい」)が decide() を呼ぶ
3. 決まったら `approval_resolved` を知らせ、approvals 表へ1行だけ追記する(書き換えない)
4. 時間切れ(既定 180 秒)なら取りやめにする

安全のための決まり:
- 許可は「その引数」にだけ効く。待ちを作るときに引数のハッシュを取り、decide() で
  同じハッシュを出さないと許可できない(許可したあとで中身がすり替わらないように)
- 待ちは同時に1件だけ。新しい承認が来たら古い待ちは取りやめ(superseded)にする
- 「はい」の文字での許可は書き込みだけ。消す・外へ送るはボタンだけ(allows_text_answer)
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol

from sentinel_core.db import new_id, now_iso
from sentinel_core.tools.base import (
    ApprovalLevel,
    ToolContext,
    ToolSpec,
    allows_session_grant,
    allows_text_answer,
    render_summary,
)

log = logging.getLogger("sentinel.approval")

# 歯車で選んだ段階を kv に置くときのキーの頭(tools.approval.files.write_note など)
LEVEL_KEY_PREFIX = "tools.approval."
# 歯車で道具をオフにしたときのキーの頭(tools.enabled.apps.open_url など)。"0" ならオフ
ENABLED_KEY_PREFIX = "tools.enabled."


class Decision(StrEnum):
    """承認の結末。approvals.decision と tool_calls.status の元になる。"""

    APPROVED = "approved"  # 許可(今回だけ)
    APPROVED_SESSION = "approved_session"  # 許可して、この会話の間はもう聞かない
    DECLINED = "declined"  # やめて
    TIMEOUT = "timeout"  # 時間切れ
    SUPERSEDED = "superseded"  # 新しい承認が来たので取りやめ

    @property
    def approved(self) -> bool:
        return self in (Decision.APPROVED, Decision.APPROVED_SESSION)


class ApprovalError(Exception):
    """decide() を受け付けられないとき(待ちが無い・ハッシュが違う・文字では許可できない)。"""


class ApprovalLog(Protocol):
    """承認の記録先(db/store.py の Store が満たす)。"""

    def add_approval(
        self,
        *,
        approval_id: str,
        session_id: str | None,
        message_id: str | None,
        tool_id: str,
        risk: str,
        args_hash: str,
        summary: str,
        tainted: bool,
        requested_at: str,
        decided_at: str,
        decision: str,
        via: str,
    ) -> None: ...


class KV(Protocol):
    def get_state(self, key: str) -> str | None: ...

    def set_state(self, key: str, value: str) -> None: ...


def args_hash(tool_id: str, args: dict[str, Any]) -> str:
    """道具 id と引数から、許可を結びつけるハッシュを作る(キーの順番に左右されない形)。"""
    canon = json.dumps(
        {"tool": tool_id, "args": args}, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


class ApprovalPolicy:
    """道具ごとの承認の段階(歯車の「道具」で選ぶ値)。kv に置き、無ければ道具の既定。"""

    def __init__(self, kv: KV | None) -> None:
        self._kv = kv

    def level(self, spec: ToolSpec) -> ApprovalLevel:
        raw = self._kv.get_state(LEVEL_KEY_PREFIX + spec.id) if self._kv else None
        try:
            return ApprovalLevel(raw) if raw else spec.approval
        except ValueError:  # 古い値・壊れた値は既定に戻す
            return spec.approval

    def set_level(self, tool_id: str, level: str) -> None:
        if self._kv is None:
            raise ValueError("段階を保存する場所がありません")
        ApprovalLevel(level)  # 知らない値なら ValueError
        self._kv.set_state(LEVEL_KEY_PREFIX + tool_id, level)

    def enabled(self, spec: ToolSpec) -> bool:
        """歯車でオンになっているか(既定はオン)。オフの道具は振り分け役に見せず、呼ばれても動かさない。"""
        raw = self._kv.get_state(ENABLED_KEY_PREFIX + spec.id) if self._kv else None
        return raw != "0"

    def set_enabled(self, tool_id: str, on: bool) -> None:
        if self._kv is None:
            raise ValueError("オン・オフを保存する場所がありません")
        self._kv.set_state(ENABLED_KEY_PREFIX + tool_id, "1" if on else "0")


@dataclass
class PendingApproval:
    """待っている承認1件。画面へ送る中身もここから作る。"""

    id: str
    spec: ToolSpec
    args: dict[str, Any]
    args_hash: str
    summary: str
    session_id: str | None
    message_id: str | None
    tainted: bool
    requested_at: str
    expires_at: str
    future: asyncio.Future[Decision] = field(repr=False)
    # エヴァが言ったセリフ(Announce の結果)。無ければ説明の文
    say: str = ""

    def event(self) -> dict[str, Any]:
        """WS の `approval_required`。引数はそのまま見せる(カードの「詳しく」)。"""
        return {
            "type": "approval_required",
            "approval_id": self.id,
            "tool_id": self.spec.id,
            "risk": str(self.spec.risk),
            "summary": self.summary,
            "say": self.say or self.summary,
            "args": self.args,
            "args_hash": self.args_hash,
            "session_id": self.session_id,
            "expires_at": self.expires_at,
            # 画面に「この会話の間は聞かなくていい」を出すか(印のあるターンでは出さない)
            "allow_session": allows_session_grant(self.spec.risk) and not self.tainted,
            # チャットの「はい」で許可できるか
            "allow_text": allows_text_answer(self.spec.risk),
        }


Publish = Callable[[dict[str, Any]], Awaitable[None]]
# 承認を聞くときに、エヴァが言うセリフを作って声に出す係(app.py が付ける)。言った文を返す
Announce = Callable[["PendingApproval", ToolContext], str | None]


class ApprovalGate:
    def __init__(
        self,
        publish: Publish | None = None,
        log_store: ApprovalLog | None = None,
        *,
        timeout_sec: float = 180.0,
    ) -> None:
        self._publish = publish  # 画面へ知らせる(EventHub.publish)。None なら知らせない(テスト)
        self._log_store = log_store
        self.timeout_sec = timeout_sec
        self._pending: PendingApproval | None = None
        self._announce: Announce | None = None
        # 「この会話の間は聞かなくていい」の許可。(会話 id, 道具 id) の組。プロセスが終われば消える
        self._session_grants: set[tuple[str, str]] = set()

    def attach_announcer(self, fn: Announce) -> None:
        """承認を聞くときのセリフ(声と吹き出し)の係を付ける(PR2)。"""
        self._announce = fn

    # --- 会話中の許可 ---

    def session_granted(self, spec: ToolSpec, ctx: ToolContext) -> bool:
        return ctx.session_id is not None and (ctx.session_id, spec.id) in self._session_grants

    def _grant_session(self, session_id: str | None, tool_id: str) -> None:
        if session_id is not None:
            self._session_grants.add((session_id, tool_id))

    # --- 待ち ---

    def pending(self) -> PendingApproval | None:
        p = self._pending
        return p if p is not None and not p.future.done() else None

    async def request(
        self,
        spec: ToolSpec,
        args: dict[str, Any],
        ctx: ToolContext,
        *,
        level: ApprovalLevel = ApprovalLevel.ALWAYS,
    ) -> tuple[Decision, str]:
        """承認を1件聞いて、決まるまで待つ。(結末, 承認の id) を返す。

        level が SESSION なら、許可されたら会話中の許可も付ける(次からは聞かない)。
        """
        old = self.pending()
        if old is not None:  # 待ちは1件だけ。古い方は取りやめ
            await self._resolve(old, Decision.SUPERSEDED, via="system")
        loop = asyncio.get_running_loop()
        now = datetime.now(UTC)
        p = PendingApproval(
            id=new_id(),
            spec=spec,
            args=args,
            args_hash=args_hash(spec.id, args),
            summary=render_summary(spec, args),
            session_id=ctx.session_id,
            message_id=ctx.message_id,
            tainted=ctx.tainted,
            requested_at=now_iso(),
            expires_at=(now + timedelta(seconds=self.timeout_sec)).isoformat(),
            future=loop.create_future(),
        )
        self._pending = p
        # エヴァのセリフ(「マスター、〜。よろしいでしょうか?」)。声に出すのは係の仕事。
        # 画面は say を吹き出しに出す。係が無い・失敗したら説明の文だけで聞く
        say: str | None = None
        if self._announce is not None:
            try:
                say = self._announce(p, ctx)
            except Exception:
                log.exception("承認のセリフを出せませんでした")
        p.say = say or p.summary
        await self._emit(p.event())
        try:
            decision = await asyncio.wait_for(asyncio.shield(p.future), self.timeout_sec)
        except TimeoutError:
            await self._resolve(p, Decision.TIMEOUT, via="system")
            decision = Decision.TIMEOUT
        except asyncio.CancelledError:  # 会話の処理ごと止められた(ターンの打ち切りなど)
            await self._resolve(p, Decision.SUPERSEDED, via="system")
            raise
        if decision.approved and level == ApprovalLevel.SESSION and allows_session_grant(spec.risk):
            self._grant_session(p.session_id, spec.id)
        return decision, p.id

    async def decide(
        self,
        approval_id: str,
        *,
        approve: bool,
        given_hash: str | None,
        scope: str = "once",
        via: str = "button",
    ) -> Decision:
        """画面(ボタン)やチャットの「はい」からの答えを受け取る。

        - given_hash: 画面が受け取った args_hash。許可のときは一致が必須
        - scope: once / session(「この会話の間は聞かなくていい」。書き込みで印が無いときだけ)
        - via: button / text。text での許可は書き込みだけ
        """
        p = self.pending()
        if p is None or p.id != approval_id:
            raise ApprovalError("その承認はもう待っていません")
        if not approve:
            decision = Decision.DECLINED
        else:
            if given_hash != p.args_hash:
                raise ApprovalError("承認の中身が変わっています。もう一度確かめてください")
            if via == "text" and not allows_text_answer(p.spec.risk):
                raise ApprovalError("この操作はボタンでだけ許可できます")
            session_ok = allows_session_grant(p.spec.risk) and not p.tainted
            if scope == "session" and session_ok:
                decision = Decision.APPROVED_SESSION
                self._grant_session(p.session_id, p.spec.id)
            else:
                decision = Decision.APPROVED
        await self._resolve(p, decision, via=via)
        return decision

    async def _resolve(self, p: PendingApproval, decision: Decision, *, via: str) -> None:
        """待ちを結末で閉じ、記録して画面へ知らせる。二重に閉じない。"""
        if p.future.done():
            return
        p.future.set_result(decision)
        if self._pending is p:
            self._pending = None
        self._record(p, decision, via)
        await self._emit({"type": "approval_resolved", "approval_id": p.id, "decision": decision})

    def _record(self, p: PendingApproval, decision: Decision, via: str) -> None:
        if self._log_store is None:
            return
        try:
            self._log_store.add_approval(
                approval_id=p.id,
                session_id=p.session_id,
                message_id=p.message_id,
                tool_id=p.spec.id,
                risk=str(p.spec.risk),
                args_hash=p.args_hash,
                summary=p.summary,
                tainted=p.tainted,
                requested_at=p.requested_at,
                decided_at=now_iso(),
                decision=str(decision),
                via=via,
            )
        except Exception:  # 記録が無くても会話は続く(tool_calls と同じ扱い)
            log.exception("承認を記録できませんでした")

    async def _emit(self, event: dict[str, Any]) -> None:
        if self._publish is None:
            return
        with contextlib.suppress(Exception):  # 画面へ知らせられなくても、待ちと記録は続ける
            await self._publish(event)
