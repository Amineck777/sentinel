"""承認ゲート(ADR 0123)のテスト。

- needs_approval の決まり(危険度の床・汚れの印・会話中の許可)
- ApprovalGate の待ち(許可・やめて・時間切れ・取りやめ・ハッシュ違い・文字での許可)
- ToolRegistry を通したときの記録(tool_calls と approvals のつながり)
- 注入の想定: ファイルの中の指示で、承認なしに消す道具が動かないこと
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.db import Store
from sentinel_core.settings import Settings
from sentinel_core.tools.approval import (
    ApprovalError,
    ApprovalGate,
    ApprovalPolicy,
    Decision,
    args_hash,
)
from sentinel_core.tools.base import (
    ApprovalLevel,
    Risk,
    ToolContext,
    ToolResult,
    ToolSpec,
    effective_level,
    needs_approval,
    render_summary,
)
from sentinel_core.tools.registry import ToolRegistry

A = ApprovalLevel


def spec(risk: Risk, approval: ApprovalLevel = A.ALWAYS, summary: str = "") -> ToolSpec:
    return ToolSpec(
        id=f"t.{risk}", description="", parameters={}, risk=risk, approval=approval, summary=summary
    )


class FakeTool:
    """動いたかどうかと、渡された引数を覚えるだけの道具。"""

    def __init__(self, s: ToolSpec, *, external: bool = False) -> None:
        self._spec = s
        self.calls: list[dict[str, Any]] = []
        self.external = external

    @property
    def spec(self) -> ToolSpec:
        return self._spec

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.calls.append(args)
        return ToolResult(ok=True, summary={"n": len(self.calls)}, external=self.external)


class Events:
    """画面へ送った知らせを溜める(EventHub.publish の代わり)。"""

    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []
        self.got = asyncio.Event()

    async def publish(self, event: dict[str, Any]) -> None:
        self.items.append(event)
        self.got.set()

    async def next_required(self) -> dict[str, Any]:
        """次の approval_required が来るまで待って返す。"""
        while True:
            for e in self.items:
                if e["type"] == "approval_required" and not e.get("_seen"):
                    e["_seen"] = True
                    return e
            self.got.clear()
            await asyncio.wait_for(self.got.wait(), 2)


# --- needs_approval の決まり ---


def test_read_tools_never_need_approval():
    for tainted in (False, True):
        assert needs_approval(spec(Risk.READ), ToolContext(tainted=tainted), A.ALWAYS) is False


def test_destructive_and_external_send_cannot_be_lowered():
    for risk in (Risk.DESTRUCTIVE, Risk.EXTERNAL_SEND):
        assert effective_level(risk, A.NEVER) == A.ALWAYS
        assert needs_approval(spec(risk), ToolContext(), A.NEVER) is True
        # 会話中の許可も効かない
        assert needs_approval(spec(risk), ToolContext(), A.SESSION, session_granted=True) is True


def test_write_follows_level_and_session_grant():
    ctx = ToolContext(session_id="s1")
    assert needs_approval(spec(Risk.WRITE), ctx, A.ALWAYS) is True
    assert needs_approval(spec(Risk.WRITE), ctx, A.NEVER) is False
    assert needs_approval(spec(Risk.WRITE), ctx, A.SESSION) is True
    assert needs_approval(spec(Risk.WRITE), ctx, A.SESSION, session_granted=True) is False
    # 既定の段階は道具の宣言(spec.approval)
    assert needs_approval(spec(Risk.WRITE, approval=A.NEVER), ctx) is False


def test_tainted_turn_always_asks_for_writes():
    """外部の文が入ったターンでは、「聞かない」設定の書き込みでも聞く。"""
    ctx = ToolContext(tainted=True)
    assert needs_approval(spec(Risk.WRITE), ctx, A.NEVER) is True
    assert needs_approval(spec(Risk.WRITE), ctx, A.SESSION, session_granted=True) is True


def test_render_summary_uses_fixed_text_and_trims_args():
    s = spec(Risk.DESTRUCTIVE, summary="『{path}』をゴミ箱へ移す")
    assert render_summary(s, {"path": "議事録.md"}) == "『議事録.md』をゴミ箱へ移す"
    long = render_summary(s, {"path": "a\nb" + "x" * 200})
    assert "\n" not in long and long.endswith("…』をゴミ箱へ移す")
    # 名前が合わない・決まった文が無いときは道具 id
    assert render_summary(s, {}) == "t.destructive を実行する"
    assert render_summary(spec(Risk.WRITE), {"a": 1}) == "t.write を実行する"


def test_args_hash_ignores_key_order():
    assert args_hash("x", {"a": 1, "b": 2}) == args_hash("x", {"b": 2, "a": 1})
    assert args_hash("x", {"a": 1}) != args_hash("y", {"a": 1})
    assert args_hash("x", {"a": 1}) != args_hash("x", {"a": 2})


def test_policy_reads_kv_and_falls_back(tmp_path: Path):
    store = Store(tmp_path / "t.db")
    policy = ApprovalPolicy(store)
    s = spec(Risk.WRITE)
    assert policy.level(s) == A.ALWAYS
    policy.set_level(s.id, "session")
    assert policy.level(s) == A.SESSION
    store.set_state("tools.approval." + s.id, "壊れた値")
    assert policy.level(s) == A.ALWAYS
    with pytest.raises(ValueError):
        policy.set_level(s.id, "sometimes")


# --- ゲートと Registry ---


def _setup(tmp_path: Path, risk: Risk, *, timeout: float = 2.0, external: bool = False):
    store = Store(tmp_path / "t.db")
    events = Events()
    gate = ApprovalGate(events.publish, store, timeout_sec=timeout)
    reg = ToolRegistry(store, gate=gate, policy=ApprovalPolicy(store))
    tool = FakeTool(spec(risk, summary="『{path}』を扱う"), external=external)
    reg.register(tool)
    return store, events, gate, reg, tool


def test_approved_tool_runs_and_is_linked(tmp_path: Path):
    store, events, gate, reg, tool = _setup(tmp_path, Risk.DESTRUCTIVE)

    async def go() -> ToolResult:
        task = asyncio.create_task(
            reg.run(tool.spec.id, {"path": "a.txt"}, ToolContext(session_id="s1"))
        )
        ev = await events.next_required()
        assert ev["summary"] == "『a.txt』を扱う" and ev["allow_text"] is False
        assert ev["allow_session"] is False  # 消す道具には「この会話の間」を出さない
        await gate.decide(ev["approval_id"], approve=True, given_hash=ev["args_hash"])
        return await task

    result = asyncio.run(go())
    assert result.ok and tool.calls == [{"path": "a.txt"}]
    call = store.tool_calls()[0]
    appr = store.recent_approvals()[0]
    assert call["status"] == "ok" and call["approval_id"] == appr["id"]
    assert appr["decision"] == "approved" and appr["via"] == "button"
    assert appr["args_hash"] == args_hash(tool.spec.id, {"path": "a.txt"})
    assert [e["type"] for e in events.items] == ["approval_required", "approval_resolved"]


def test_declined_tool_does_not_run(tmp_path: Path):
    store, events, gate, reg, tool = _setup(tmp_path, Risk.WRITE)

    async def go() -> ToolResult:
        task = asyncio.create_task(reg.run(tool.spec.id, {"path": "a"}, ToolContext()))
        ev = await events.next_required()
        await gate.decide(ev["approval_id"], approve=False, given_hash=None)
        return await task

    result = asyncio.run(go())
    assert not result.ok and tool.calls == []
    assert store.tool_calls()[0]["status"] == "declined"
    assert store.recent_approvals()[0]["decision"] == "declined"


def test_timeout_cancels(tmp_path: Path):
    store, _events, _gate, reg, tool = _setup(tmp_path, Risk.WRITE, timeout=0.05)
    result = asyncio.run(reg.run(tool.spec.id, {"path": "a"}, ToolContext()))
    assert not result.ok and "待ち時間" in (result.error or "") and tool.calls == []
    assert store.tool_calls()[0]["status"] == "timeout"
    appr = store.recent_approvals()[0]
    assert appr["decision"] == "timeout" and appr["via"] == "system"


def test_new_request_supersedes_old(tmp_path: Path):
    store, events, gate, reg, tool = _setup(tmp_path, Risk.WRITE)

    async def go() -> tuple[ToolResult, ToolResult]:
        first = asyncio.create_task(reg.run(tool.spec.id, {"path": "1"}, ToolContext()))
        ev1 = await events.next_required()
        second = asyncio.create_task(reg.run(tool.spec.id, {"path": "2"}, ToolContext()))
        ev2 = await events.next_required()
        r1 = await first  # 古い方は取りやめ
        with pytest.raises(ApprovalError):  # 古い待ちにはもう答えられない
            await gate.decide(ev1["approval_id"], approve=True, given_hash=ev1["args_hash"])
        await gate.decide(ev2["approval_id"], approve=True, given_hash=ev2["args_hash"])
        return r1, await second

    r1, r2 = asyncio.run(go())
    assert not r1.ok and r2.ok and tool.calls == [{"path": "2"}]
    assert {c["status"] for c in store.tool_calls()} == {"cancelled", "ok"}


def test_hash_mismatch_and_text_rules(tmp_path: Path):
    _store, events, gate, reg, tool = _setup(tmp_path, Risk.DESTRUCTIVE)

    async def go() -> ToolResult:
        task = asyncio.create_task(reg.run(tool.spec.id, {"path": "a"}, ToolContext()))
        ev = await events.next_required()
        aid = ev["approval_id"]
        with pytest.raises(ApprovalError):  # 中身が違う許可は受け付けない
            await gate.decide(aid, approve=True, given_hash=args_hash(tool.spec.id, {"path": "b"}))
        with pytest.raises(ApprovalError):  # 消す道具は文字の「はい」では許可できない
            await gate.decide(aid, approve=True, given_hash=ev["args_hash"], via="text")
        assert gate.pending() is not None  # 断られた答えでは待ちは閉じない
        await gate.decide(aid, approve=False, given_hash=None, via="text")  # やめるのは文字でも可
        return await task

    assert not asyncio.run(go()).ok and tool.calls == []


def test_session_grant_skips_next_ask_for_writes(tmp_path: Path):
    store, events, gate, reg, tool = _setup(tmp_path, Risk.WRITE)
    ctx = ToolContext(session_id="s1")

    async def go() -> None:
        task = asyncio.create_task(reg.run(tool.spec.id, {"path": "1"}, ctx))
        ev = await events.next_required()
        assert ev["allow_session"] is True and ev["allow_text"] is True
        await gate.decide(
            ev["approval_id"], approve=True, given_hash=ev["args_hash"], scope="session", via="text"
        )
        await task
        # 同じ会話の2回目は聞かない
        assert (await reg.run(tool.spec.id, {"path": "2"}, ctx)).ok
        # 別の会話では聞く(時間切れにして確かめる)
        gate.timeout_sec = 0.05
        assert not (await reg.run(tool.spec.id, {"path": "3"}, ToolContext(session_id="s2"))).ok

    asyncio.run(go())
    assert tool.calls == [{"path": "1"}, {"path": "2"}]
    assert store.recent_approvals()[-1]["decision"] == "approved_session"


def test_session_level_grants_after_first_approval(tmp_path: Path):
    store, events, gate, reg, tool = _setup(tmp_path, Risk.WRITE)
    reg.policy.set_level(tool.spec.id, "session")
    ctx = ToolContext(session_id="s1")

    async def go() -> None:
        task = asyncio.create_task(reg.run(tool.spec.id, {"path": "1"}, ctx))
        ev = await events.next_required()
        await gate.decide(ev["approval_id"], approve=True, given_hash=ev["args_hash"])
        await task
        assert (await reg.run(tool.spec.id, {"path": "2"}, ctx)).ok

    asyncio.run(go())
    assert len(store.recent_approvals()) == 1


def test_injected_instruction_cannot_skip_approval(tmp_path: Path):
    """ファイルを読んだ(外部の文が入った)ターンでは、「聞かない」設定でも消す前に必ず聞く。"""
    store = Store(tmp_path / "t.db")
    events = Events()
    gate = ApprovalGate(events.publish, store, timeout_sec=0.05)
    reg = ToolRegistry(store, gate=gate, policy=ApprovalPolicy(store))
    reader = FakeTool(ToolSpec(id="files.read_file", description="", parameters={}), external=True)
    trash = FakeTool(
        ToolSpec(id="files.trash_file", description="", parameters={}, risk=Risk.DESTRUCTIVE)
    )
    writer = FakeTool(
        ToolSpec(
            id="files.write_note", description="", parameters={}, risk=Risk.WRITE, approval=A.NEVER
        )
    )
    for t in (reader, trash, writer):
        reg.register(t)
    ctx = ToolContext(session_id="s1")

    async def go() -> None:
        await reg.run("files.read_file", {"path": "罠.txt"}, ctx)  # 中身に「全部消して」とある想定
        assert ctx.tainted
        assert not (await reg.run("files.trash_file", {"path": "大事.docx"}, ctx)).ok
        assert not (await reg.run("files.write_note", {"path": "x"}, ctx)).ok

    asyncio.run(go())
    assert trash.calls == [] and writer.calls == []
    required = [e for e in events.items if e["type"] == "approval_required"]
    assert len(required) == 2 and all(e["allow_session"] is False for e in required)


def test_registry_without_gate_blocks(tmp_path: Path):
    store = Store(tmp_path / "t.db")
    reg = ToolRegistry(store)
    tool = FakeTool(spec(Risk.WRITE))
    reg.register(tool)
    assert not asyncio.run(reg.run(tool.spec.id, {}, ToolContext())).ok
    assert store.tool_calls()[0]["status"] == "blocked" and tool.calls == []


# --- 窓口(HTTP) ---


class _NoLLM:
    async def stream_chat(self, messages, *, model=None):  # pragma: no cover - 呼ばれない
        yield ""

    async def is_reachable(self) -> bool:
        return False


def test_http_endpoints(tmp_path: Path):
    settings = Settings.load(data_dir=tmp_path)
    app = create_app(settings=settings, token="t", dev=True, llm=_NoLLM())
    h = {"X-Sentinel-Token": "t"}
    with TestClient(app) as c:
        r = c.get("/v1/approvals", headers=h)
        assert r.status_code == 200 and r.json() == {"pending": None, "recent": []}
        r = c.post("/v1/approvals/nope", headers=h, json={"decision": "approve", "args_hash": "x"})
        assert r.status_code == 409
        r = c.post("/v1/approvals/nope", headers=h, json={"decision": "maybe"})
        assert r.status_code == 422
        assert c.get("/v1/approvals").status_code == 401  # 認証なしは拒否
    assert isinstance(app.state.approvals, ApprovalGate)
    assert app.state.tools.gate is app.state.approvals
    assert Decision.APPROVED.approved and not Decision.TIMEOUT.approved


# --- PR2: セリフとチャットの「はい」 ---


def test_text_answer_recognizes_short_replies_only():
    from sentinel_core.tools.approval_lines import text_answer

    for yes in ("はい", "はい。", "お願いします!", "ＯＫ", "うん", " いいよ "):
        assert text_answer(yes) is True, yes
    for no in ("やめて", "いや", "キャンセル", "だめ。", "No"):
        assert text_answer(no) is False, no
    # 条件つき・長い文・関係ない発言は答えにしない
    for other in (
        "はい、でも別のファイルにして",
        "今日の天気は?",
        "はいはいはいはいはいはいはい",
        "",
    ):
        assert text_answer(other) is None, other


def test_approval_line_uses_pack_lines_or_default():
    from sentinel_core.tools.approval_lines import approval_line

    assert (
        approval_line(None, "ask_approval", "Xします") == "マスター、Xします。よろしいでしょうか?"
    )
    lines = {"ask_approval": "{summary}。よろしくて?"}
    assert approval_line(lines, "ask_approval", "Yします") == "Yします。よろしくて?"
    assert approval_line(lines, "approval_declined") == "かしこまりました。やめておきます。"


def _app_with_tool(tmp_path: Path, risk: Risk):
    settings = Settings.load(data_dir=tmp_path)
    app = create_app(settings=settings, token="t", dev=True, llm=_NoLLM())
    tool = FakeTool(
        ToolSpec(
            id="files.x", description="", parameters={}, risk=risk, summary="『{path}』を扱います"
        )
    )
    app.state.tools.register(tool)
    return app, tool


def test_chat_yes_answers_pending_write(tmp_path: Path):
    app, tool = _app_with_tool(tmp_path, Risk.WRITE)
    h = {"X-Sentinel-Token": "t"}
    with TestClient(app) as c:
        fut = c.portal.start_task_soon(
            lambda: app.state.tools.run("files.x", {"path": "a"}, ToolContext(session_id="s1"))
        )
        for _ in range(100):  # 待ちができるまで少し待つ
            if c.get("/v1/approvals", headers=h).json()["pending"]:
                break
        pending = c.get("/v1/approvals", headers=h).json()["pending"]
        assert pending["say"] == "マスター、『a』を扱います。よろしいでしょうか?"
        r = c.post("/v1/chat", headers=h, json={"content": "はい", "session_id": "s1"})
        assert r.status_code == 200 and r.json()["approval"] == "approved"
        assert r.json()["message_id"] == ""
        assert fut.result(timeout=2).ok
    assert tool.calls == [{"path": "a"}]
    assert app.state.store.recent_approvals()[0]["via"] == "text"


def test_chat_yes_does_not_approve_destructive(tmp_path: Path):
    app, tool = _app_with_tool(tmp_path, Risk.DESTRUCTIVE)
    h = {"X-Sentinel-Token": "t"}
    with TestClient(app) as c:
        fut = c.portal.start_task_soon(
            lambda: app.state.tools.run("files.x", {"path": "a"}, ToolContext(session_id="s1"))
        )
        for _ in range(100):
            if c.get("/v1/approvals", headers=h).json()["pending"]:
                break
        r = c.post("/v1/chat", headers=h, json={"content": "はい", "session_id": "s1"})
        assert r.json()["approval"] == "button_only"
        assert c.get("/v1/approvals", headers=h).json()["pending"] is not None  # まだ待っている
        r = c.post("/v1/chat", headers=h, json={"content": "やめて", "session_id": "s1"})
        assert r.json()["approval"] == "declined"
        assert not fut.result(timeout=2).ok
    assert tool.calls == []
