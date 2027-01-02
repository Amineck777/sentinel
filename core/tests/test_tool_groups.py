"""話に出たアプリの道具だけにしぼる係と、承認の前に中身を確定する段(ADR 0133)のテスト。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from sentinel_core.agent.tool_groups import ToolGroups
from sentinel_core.agent.tool_step import ToolChoice, ToolStep
from sentinel_core.evals.cases import load_cases
from sentinel_core.tools.approval import ApprovalGate
from sentinel_core.tools.base import AskBack, Risk, ToolContext, ToolResult, ToolSpec
from sentinel_core.tools.registry import ToolRegistry

CASES = Path(__file__).parents[2] / "character_pack_template" / "evals" / "cases"

LOCAL_IDS = ["files.write_note", "files.trash_file", "apps.open_app", "system.set_timer"]
APP_IDS = ["calendar.list_events", "calendar.create_event", "music.control"]


def _spec(tool_id: str) -> ToolSpec:
    return ToolSpec(id=tool_id, description=tool_id, parameters={"type": "object"})


SPECS = [_spec(i) for i in LOCAL_IDS + APP_IDS]


def _names(*texts: str, specs: list[ToolSpec] = SPECS) -> set[str]:
    return {s.id.split(".")[0] for s in ToolGroups().narrow(specs, texts)}


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("明日の予定は?", {"calendar"}),
        ("歯医者っていつだっけ", {"calendar"}),
        ("次の曲にして", {"music"}),
        ("この歌なに?", {"music"}),
        # 動きだけの言葉では、ゴミ箱の道具を見せない
        ("歯医者の予定を消して", {"calendar"}),
        # 手元の道具のはっきりした言葉もあれば、その道具だけ足す
        ("明日の予定をメモして", {"calendar", "files"}),
        ("会議の10分後に知らせて", {"calendar", "system"}),
        # アプリの言葉が無ければ、今までと同じ
        ("メモして", {"files", "apps", "system"}),
        ("曲がったことが嫌い", {"files", "apps", "system"}),
        ("消して", {"files", "apps", "system"}),
    ],
)
def test_narrow_by_words(text: str, want: set[str]):
    assert _names(text) == want


def test_short_reply_follows_the_earlier_topic():
    assert _names("予定を入れて", "火曜", "15時") == {"calendar"}
    # 「場所」は手元の道具の動きの言葉だが、予定の話の続きとして読む
    assert _names("予定を入れて", "場所は渋谷で") == {"calendar"}
    # はっきり別の話になったら切り替わる。古すぎる話も引きずらない
    assert _names("予定を入れて", "やっぱりメモして") == {"files", "apps", "system"}
    assert _names("予定を入れて", "うん", "うん", "はい") == {"files", "apps", "system"}


def test_unconnected_app_changes_nothing():
    local = [_spec(i) for i in LOCAL_IDS]
    assert ToolGroups().narrow(local, ["明日の予定は?"]) == local
    assert ToolGroups().apps_in("明日の予定は?", local) == set()


def test_extra_words_from_config():
    groups = ToolGroups({"music": ["ジャズ"]})
    assert groups.apps_in("ジャズかけて", SPECS) == {"music"}


def test_every_eval_case_can_still_see_its_tool():
    """評価セットの全問で、正解の道具がしぼり込みで消えていないこと(LLM なしで確かめる)。"""
    cases = [c for c in load_cases(CASES) if c.tool is not None and c.tool.use != "none"]
    ids = {c.tool.use for c in cases if c.tool} | set(APP_IDS)
    specs = [_spec(i) for i in sorted(ids)]
    for c in cases:
        assert c.tool is not None
        seen = {s.id for s in ToolGroups().narrow(specs, [t.user for t in c.turns])}
        assert c.tool.use in seen, c.id


# --- 承認の前に中身を確定する(prepare) ---

EVENT_SPEC = ToolSpec(
    id="calendar.create_event",
    description="予定を入れる",
    parameters={
        "type": "object",
        "properties": {"title": {"type": "string"}, "day": {"type": "string"}},
        "required": ["title", "day"],
    },
    risk=Risk.WRITE,
    summary="{day}に『{title}』を入れます",
)


class EventTool:
    """「火曜」を日付に直す、にせの予定の道具。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    @property
    def spec(self) -> ToolSpec:
        return EVENT_SPEC

    def prepare(self, args: dict[str, Any]) -> dict[str, Any]:
        if args["day"] == "いつか":
            raise AskBack("day")
        if args["day"] == "昨日":
            raise ValueError("その日はもう過ぎています")
        return {**args, "day": "1月5日(火)"}

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        self.calls.append(args)
        return ToolResult(ok=True, data={"text": "入れました"})


class Log:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def add_tool_call(self, **row: Any) -> str:
        self.rows.append(row)
        return "id"


class NoLLM:
    """このテストでは LLM に聞かない(聞いたら失敗にする)。"""

    async def complete_json(self, messages: Any, *, model: str | None = None) -> str:
        raise AssertionError(json.dumps(messages, ensure_ascii=False))


def _run(day: str):
    tool, log, asked = EventTool(), Log(), []

    async def go():
        async def publish(ev: dict[str, Any]) -> None:
            if ev["type"] == "approval_required":
                asked.append(ev)
                # カードを見てすぐ許可する(ゲートが待ち始めてから答えるよう、別のタスクで)
                answer = gate.decide(ev["approval_id"], approve=True, given_hash=ev["args_hash"])
                tasks.append(asyncio.get_running_loop().create_task(answer))

        tasks: list[asyncio.Task[Any]] = []
        gate = ApprovalGate(publish, timeout_sec=5)
        reg = ToolRegistry(log, gate=gate)
        reg.register(tool)
        step = ToolStep(reg, NoLLM())  # type: ignore[arg-type]
        choice = ToolChoice(EVENT_SPEC, {"title": "歯医者", "day": day})
        return step, await step.run(choice, ToolContext(session_id="s"))

    step, out = asyncio.run(go())
    return tool, log, asked, step, out


def test_card_hash_run_and_log_use_the_prepared_args():
    tool, log, asked, step, out = _run("火曜")
    fixed = {"title": "歯医者", "day": "1月5日(火)"}
    assert asked[0]["summary"] == "1月5日(火)に『歯医者』を入れます"
    assert asked[0]["args"] == fixed and tool.calls == [fixed]
    assert log.rows[0]["arguments"] == fixed
    # 返事の材料と、浮かぶパネルの文も確定したあとの中身
    assert "1月5日(火)に" in step.build_block(out)
    event = step.result_event(out, "s")
    assert event is not None and event["what"] == "1月5日(火)に『歯医者』を入れます"


def test_unreadable_args_ask_back_before_approval():
    tool, log, asked, step, out = _run("いつか")
    assert out.status == "missing" and asked == [] and tool.calls == [] and log.rows == []
    assert "day が分かりませんでした" in step.build_block(out)


def test_bad_args_fail_before_approval():
    tool, log, asked, step, out = _run("昨日")
    assert asked == [] and tool.calls == [] and log.rows[0]["status"] == "error"
    assert "もう過ぎています" in (step.fixed_line(out, None) or "")
