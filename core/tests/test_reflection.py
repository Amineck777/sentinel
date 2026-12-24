"""夜の振り返り(ADR 0129)のテスト。モデルは偽物を使う。

- 日の区切り・夜の時間帯
- 申し送り: 作れる項目だけ・期限・採用の決め方・価値観は提案だけ
- 学習データの候補: 名前を伏せて書き出す・形
- 今日の振り返り: 長さの上限
- 小テストは dev だけ(test 分割は使わない)
- 係の本体(アプリを通して): 手順を最後まで進める・申し送りが返事に入る・
  話しかけられたら止まり、続きから進める・いつ始めるか
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.evals.cases import load_cases
from sentinel_core.evals.rules import StyleRules
from sentinel_core.reflection import diary, lora, measure, notes
from sentinel_core.reflection.days import day_of, is_night, parse_hhmm
from sentinel_core.reflection.gather import ReplyItem
from sentinel_core.reflection.service import local_now
from sentinel_core.settings import Settings

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}
RULES = StyleRules(first_person="私", call_name="マスター", politeness="polite")


def at(hour: int, minute: int = 0, day: int = 21) -> datetime:
    return datetime(2026, 12, day, hour, minute).astimezone()


# --- 日の区切り・夜 ---


def test_day_boundary_and_night() -> None:
    assert day_of(at(4, 59), 5) == date(2026, 12, 20)  # 朝5時までは前の日
    assert day_of(at(5, 0), 5) == date(2026, 12, 21)
    bed, wake = parse_hhmm("24:00", "24:00"), parse_hhmm("07:00", "07:00")
    assert is_night(at(1), bed, wake) and is_night(at(6, 59), bed, wake)
    assert not is_night(at(7), bed, wake) and not is_night(at(23, 59), bed, wake)
    # 23時に寝る人(日をまたぐ)
    assert is_night(at(23, 30), parse_hhmm("23:00", "24:00"), wake)
    assert parse_hhmm("おかしな値", "07:00") == 7 * 60


# --- 申し送り ---


def _probe(passed: list[bool], problems: list[list[str]], axes: list[str] | None = None) -> Any:
    r = measure.ProbeResult(ids=[f"c{i}" for i in range(len(passed))], passed=passed, axes=[])
    r.axes = axes or ["A"] * len(passed)
    r.problems = problems
    return r


def test_note_texts_only_for_allowed_kinds() -> None:
    assert "マスター" in (notes.note_text("call_name", RULES) or "")
    assert "私" in (notes.note_text("first_person", RULES) or "")
    # 価値観・境界、空の返事、期待の外れ、小テストの低下は申し送りにしない
    for kind in ("axis:C", "empty", "think_leak", "expect", "probe"):
        assert notes.note_text(kind, RULES) is None
    assert "axis:C" in notes.PROPOSAL_ONLY


def test_adopt_needs_improvement_and_no_fewer_passes() -> None:
    before = _probe([False, True], [["call_name"], []])
    better = _probe([True, True], [[], []])
    worse = _probe([True, False], [[], ["too_long"]])  # その項目は減ったが合格が減らない…
    assert notes.adopt("call_name", before, better)
    # 合格の数は同じだが、ほかの項目が出た → 合格の数が同じなら採用(その項目は減った)
    assert notes.adopt("call_name", before, worse)
    fewer = _probe([False, False], [[], ["too_long"]])
    assert not notes.adopt("call_name", before, fewer)  # 合格が減ったら使わない
    same = _probe([False, True], [["call_name"], []])
    assert not notes.adopt("call_name", before, same)  # 良くならなければ使わない


def test_note_store_expiry_lines_and_proposals(tmp_path: Path) -> None:
    from sentinel_core.db import Store

    store = Store(tmp_path / "s.db")
    ns = notes.NoteStore(store.path)
    now = at(2)
    kw = dict(character_id="eva", reason="r", run_id="run1", before=50.0, after=80.0, now=now)
    n1 = ns.add(kind="call_name", text="呼ぶのは1回", adopted=True, days=3, **kw)  # type: ignore[arg-type]
    ns.add(kind="too_long", text="短く", adopted=False, days=3, **kw)  # type: ignore[arg-type]
    assert [n.text for n in ns.active("eva", now)] == ["呼ぶのは1回"]  # 不採用は使わない
    assert ns.lines("eva", now, 120) == ["呼ぶのは1回"]
    ns.renew(n1.id, now + timedelta(days=2), 3)  # 2日目に同じぶれがまた出た
    assert len(ns.active("eva", now + timedelta(days=4))) == 1  # 延ばしたので4日目も使う
    assert ns.active("eva", now + timedelta(days=6)) == []  # 期限切れ
    assert ns.tried_recently("eva", "too_long", now - timedelta(days=1))
    block = notes.note_block(["呼ぶのは1回"])
    assert block is not None and block.startswith(notes.NOTE_HEADER)
    assert notes.note_block([]) is None
    # 提案は同じ種類で1つだけ。決めても人格の文は変えない(記録だけ)
    pid = ns.propose(
        character_id="eva", kind="call_name", text="t", reason="r", run_id="a", now=now
    )
    again = ns.propose(
        character_id="eva", kind="call_name", text="t", reason="r", run_id="b", now=now
    )
    assert pid and again is None
    assert ns.proposals()[0]["run_ids"] == ["a", "b"]
    assert ns.decide(pid, "accept", now)
    with pytest.raises(ValueError):
        ns.decide(pid, "delete", now)


# --- 学習データの候補 ---


def _item(mid: str, reply: str, user: str = "紅茶を淹れて", **kw: Any) -> ReplyItem:
    base: dict[str, Any] = dict(
        message_id=mid,
        session_id="s1",
        created_at="2026-12-21T12:00:00Z",
        reply=reply,
        user=user,
        context=[],
        next_user=None,
        model="eva",
        persona_hash="abcdef1234567890",
    )
    base.update(kw)
    return ReplyItem(**base)


def test_mask_and_export_format(tmp_path: Path) -> None:
    from sentinel_core.db import Store

    store = Store(tmp_path / "s.db")
    cs = lora.CandidateStore(store.path)
    item = _item("m1", "佐藤さんにお伝えしておきます。", user="佐藤さんに伝えて")
    cid = cs.add(
        character_id="eva", run_id="r", kind="rewrite", item=item,
        reply="佐藤様にお伝えいたします。", rejected="佐藤さんに言っとく。", score=2,
        reason="丁寧語", emotion="calm", now=at(2),
    )  # fmt: skip
    assert cs.has_message("m1")
    assert cs.decide(cid, "accept", at(3))
    out = cs.export(tmp_path / "out", at(4), names=["佐藤"])
    assert out["count"] == 1
    line = json.loads(Path(out["path"]).read_text(encoding="utf-8").splitlines()[0])
    assert line["source"] == "log-rewrite" and line["category"] == "log"
    assert line["messages"][-1] == {"role": "assistant", "content": "〇〇様にお伝えいたします。"}
    assert "佐藤" not in json.dumps(line, ensure_ascii=False)  # 名前は全部伏せる
    assert line["rejected"] == "〇〇さんに言っとく。"
    assert line["persona_version"] == "abcdef123456"
    # 書き出したものは変えられない・二度書き出さない
    assert not cs.decide(cid, "reject", at(5))
    assert cs.export(tmp_path / "out", at(5), names=[])["count"] == 0
    with pytest.raises(ValueError):
        cs.decide(cid, "accept", at(5), messages=[{"role": "user", "content": "x"}])


def test_pick_good_and_rewrite() -> None:
    items = [
        _item("a", "承知いたしました。すぐにお持ちいたします。"),
        _item("b", "承知いたしました。すぐにお持ちいたします。", session_id="s2"),  # 似ている
        _item("c", "マスター、マスター、やるよ。"),
        _item("d", "かしこまりました。", user=""),  # エヴァから話しかけた → 使わない
    ]
    problems = {"c": ["call_name", "politeness"]}
    scores = {"a": {"score": 5}, "b": {"score": 5}, "c": {"score": 2}}
    good = lora.pick_good(items, problems, scores, min_score=4, limit=5)
    assert [g.message_id for g in good] == ["a"]
    bad = lora.pick_rewrite(items, problems, scores, low=2, limit=5)
    assert [b.message_id for b in bad] == ["c"]


# --- 今日の振り返り ---


def test_diary_parse_limits() -> None:
    text = json.dumps(
        {"diary": "**一行目。**\n二行目。\n三行目。\n四行目。", "insight": "紅茶が好き"},
        ensure_ascii=False,
    )
    got = diary.parse(text, 200)
    assert got.text == "一行目。\n二行目。\n三行目。"  # 太字を外し、3行まで
    assert got.insight == "紅茶が好き"
    long = diary.parse(json.dumps({"diary": "あ。" * 200}, ensure_ascii=False), 50)
    assert len(long.text) <= 50 and long.text.endswith("。")
    with pytest.raises(diary.DiaryError):
        diary.parse('{"diary": ""}', 200)


# --- 小テストは dev だけ ---


def _write_cases(pack: Path) -> None:
    d = pack / "evals" / "cases"
    d.mkdir(parents=True)
    dev = "".join(
        f"- id: d{i}\n  axis: A\n  split: dev\n  turns:\n    - user: 調子はいかが{i}\n"
        for i in range(4)
    )
    test = "- id: t1\n  axis: A\n  split: test\n  turns:\n    - user: テスト分割の問い\n"
    tool = (
        "- id: f1\n  axis: F\n  split: dev\n  tool: {use: none}\n  turns:\n    - user: 道具の問い\n"
    )
    (d / "a.yaml").write_text(dev + test + tool, encoding="utf-8")


def test_probe_cases_use_dev_only(tmp_path: Path) -> None:
    _write_cases(tmp_path)
    cases = load_cases(tmp_path / "evals" / "cases")
    picked = measure.probe_cases(cases, offset=3, n=12)
    assert {c.id for c in picked} == {"d0", "d1", "d2", "d3"}  # test と道具の軸は使わない
    assert measure.probe_cases(cases, offset=1, n=2)[0].id == "d1"  # 毎晩ずらす


# --- 係の本体(アプリを通して) ---


GOOD = "承知いたしました。すぐにご用意いたします。"
BAD = "マスター、承知しました。マスター、すぐにいたします。"  # 呼び方が2回だけの違反


class FakeLLM:
    """プロンプトの種類を見て、それらしい答えを返す LLM。送られた文を全部覚える。"""

    def __init__(self) -> None:
        self.sent: list[list[dict[str, str]]] = []
        self.block: asyncio.Event | None = None  # 審査の途中で止めたいとき
        self.judging = asyncio.Event()

    def _answer(self, messages: list[dict[str, str]]) -> str:
        system = messages[0]["content"] if messages[0]["role"] == "system" else ""
        last = messages[-1]["content"]
        if system == measure.JUDGE_SYSTEM:
            # 採点するのは最後の「キャラ:」の行だけ(前の会話に悪い返事があっても見ない)
            target = [ln for ln in last.splitlines() if ln.startswith("キャラ: ")][-1]
            score = 2 if "すぐにいたします" in target else 5
            axis = "A" if score == 2 else "none"
            return json.dumps({"score": score, "axis": axis, "reason": "口調"}, ensure_ascii=False)
        if "書き直しの練習" in last:
            return json.dumps({"reply": "かしこまりました。ただちに取りかかります。"})
        if "振り返りの記録" in last:
            return json.dumps(
                {
                    "diary": "今日はマスターと紅茶の話をしました。\n穏やかな一日でした。",
                    "insight": "",
                },
                ensure_ascii=False,
            )
        # 小テスト・ふだんの返事: 申し送り(呼び方は1回)があれば守る
        if "最初の1回だけ" in system:
            return GOOD
        return BAD

    async def stream_chat(
        self, messages: list[dict[str, str]], *, model: str | None = None
    ) -> AsyncIterator[str]:
        self.sent.append(messages)
        if messages[0]["content"] == measure.JUDGE_SYSTEM and self.block is not None:
            self.judging.set()
            await self.block.wait()
        yield self._answer(messages)

    async def is_reachable(self) -> bool:
        return True


def _client(tmp_path: Path, llm: FakeLLM, extra: str = "") -> TestClient:
    pack = tmp_path / "characters" / "eva"
    (pack / "persona").mkdir(parents=True)
    (pack / "character.yaml").write_text(
        "schema_version: 1\nid: eva\ndisplay_name: エヴァ\n"
        'style:\n  first_person: "私"\n  second_person: "マスター"\n  politeness: "polite"\n',
        encoding="utf-8",
    )
    (pack / "persona" / "persona.md").write_text("テスト人格。", encoding="utf-8")
    _write_cases(pack)
    (tmp_path / "config.yaml").write_text(
        "character:\n  active: eva\nproactive:\n  tick_seconds: 0\n"
        "reflection:\n  check_seconds: 0\n  startup_grace_minutes: 0\n" + extra,
        encoding="utf-8",
    )
    settings = Settings.load(data_dir=tmp_path)
    app = create_app(settings=settings, token=TOKEN, dev=True, llm=llm)  # type: ignore[arg-type]
    return TestClient(app)


def _talk(c: TestClient, pairs: list[tuple[str, str]]) -> None:
    store = c.app.state.store  # type: ignore[attr-defined]
    sid = store.ensure_session(None, "eva")
    for user, reply in pairs:
        store.add_message(sid, "user", user, character_id="eva")
        store.add_message(sid, "assistant", reply, model="eva", character_id="eva")


def _later(minutes: float = 2) -> Any:
    """振り返りの時計(発言の時刻より少し後にする。発言は本物の時計で記録されるため)。"""
    return lambda: local_now() + timedelta(minutes=minutes)


def test_full_run_makes_note_candidates_and_diary(tmp_path: Path) -> None:
    llm = FakeLLM()
    with _client(tmp_path, llm) as c:
        svc = c.app.state.reflection  # type: ignore[attr-defined]
        svc._clock = _later()
        _talk(c, [("紅茶を淹れて", GOOD), ("急いで", BAD), ("ありがとう", GOOD)])
        out = c.portal.call(svc.run, "manual")  # type: ignore[union-attr]
        assert out["status"] == "done", out
        run = out["run"]
        assert [s["result"] for s in run["steps"]] == ["done"] * 6
        m = run["stats"]["measure"]
        assert m["rules"]["violations"]["call_name"] == 1
        assert [d["kind"] for d in m["drift"]] == ["call_name"]
        # 申し送りを試し、小テストが良くなったので使う
        tried = run["stats"]["fix"]["tried"]
        assert tried["kind"] == "call_name" and tried["adopted"], tried
        assert svc.note_block() is not None
        # test 分割のケースは一度も流さない
        assert not any("テスト分割の問い" in m["content"] for msgs in llm.sent for m in msgs)
        # 学習データの候補: よい返事と、書き直し(元の返事は rejected)
        rows = svc.candidates.listing()
        kinds = sorted(r["kind"] for r in rows)
        assert kinds == ["good", "rewrite"], rows
        rw = next(r for r in rows if r["kind"] == "rewrite")
        assert rw["rejected"] == BAD
        # 今日の振り返りはエヴァ自身の出来事として残り、朝の挨拶に渡せる
        assert run["stats"]["diary"]["episode_id"]
        assert "紅茶の話" in (svc.morning_note() or "")
        # 同じ日はもう一度始めない(夜の見張りから)。新しい会話も無い
        assert svc.runs.has_day("eva", run["day"])


def test_notes_go_right_after_persona(tmp_path: Path) -> None:
    llm = FakeLLM()
    with _client(tmp_path, llm) as c:
        svc = c.app.state.reflection  # type: ignore[attr-defined]
        svc.notes.add(
            character_id="eva", kind="call_name", text="「マスター」と呼ぶのは最初の1回だけにする",
            reason="r", run_id="x", before=0.0, after=100.0, adopted=True, now=local_now(), days=3,
        )  # fmt: skip
        chat = c.app.state.chat  # type: ignore[attr-defined]
        got = c.portal.call(lambda: chat.quick_line("こんにちは", timeout=5))  # type: ignore[union-attr]
        assert got is not None and got[0] == GOOD  # 申し送りを読んで、呼び方を1回にした
        from sentinel_core.agent.prompts import build_system

        reg = c.app.state.characters  # type: ignore[attr-defined]
        persona = build_system(reg.active_pack(), reg.active_fragment())
        system = llm.sent[-1][0]["content"]
        assert persona and "テスト人格。" in persona
        # 人格の文のすぐ後ろ(内面メモより前)
        assert system.startswith(persona + "\n\n" + notes.NOTE_HEADER)
        # 歯車で申し送りを切れば入れない
        c.patch("/v1/reflection/settings", headers=H, json={"notes": False})
        assert svc.note_block() is None


def test_pause_on_user_activity_and_resume(tmp_path: Path) -> None:
    llm = FakeLLM()
    with _client(tmp_path, llm) as c:
        svc = c.app.state.reflection  # type: ignore[attr-defined]
        svc._clock = _later()
        _talk(c, [("紅茶を淹れて", GOOD), ("急いで", BAD)])

        async def run_and_interrupt() -> dict[str, Any]:
            llm.block = asyncio.Event()
            task = asyncio.create_task(svc.run("manual"))
            await asyncio.wait_for(llm.judging.wait(), 5)  # 審査の途中まで進んだ
            c.app.state.memory.on_user_activity()  # type: ignore[attr-defined]
            return await task

        out = c.portal.call(run_and_interrupt)  # type: ignore[union-attr]
        assert out["status"] == "paused", out
        steps = {s["name"]: s["result"] for s in out["run"]["steps"]}
        assert steps["read"] == steps["memory"] == "done" and steps["measure"] is None
        assert svc.runs.unfinished("eva") is not None
        # 続き: 済んだ手順はやり直さず、ぶれを測るところから
        llm.block = None
        sent_before = len(llm.sent)
        again = c.portal.call(svc.run, "manual")  # type: ignore[union-attr]
        assert again["status"] == "done" and again["run"]["id"] == out["run"]["id"]
        assert len(llm.sent) > sent_before
        assert svc.runs.unfinished("eva") is None


def test_due_night_catchup_and_idle(tmp_path: Path) -> None:
    llm = FakeLLM()
    with _client(tmp_path, llm) as c:
        svc = c.app.state.reflection  # type: ignore[attr-defined]
        store = c.app.state.store  # type: ignore[attr-defined]
        _talk(c, [("紅茶を淹れて", GOOD)])
        last = store.last_message_at("eva")
        assert last is not None
        # 発言の30分後(夜に見せかける)
        svc._bed, svc._wake = 0, 24 * 60 - 1  # 一日じゅう「夜」
        assert svc.due(last.astimezone() + timedelta(minutes=10)) is None  # まだ30分たっていない
        assert svc.due(last.astimezone() + timedelta(minutes=31)) == "night"
        # PC を触っている(シェルの知らせ)なら始めない
        svc._presence_idle = lambda now: 3.0
        assert svc.due(last.astimezone() + timedelta(minutes=31)) is None
        svc._presence_idle = lambda now: None
        # 歯車で切れば始めない
        svc.settings.update({"enabled": False})
        assert svc.due(last.astimezone() + timedelta(minutes=31)) is None
        svc.settings.update({"enabled": True})
        # 昼: 夜に動けなかった日の分を、翌日の空き時間に(20分)
        svc._bed, svc._wake = 0, 1  # 夜はほぼ無い
        next_day = last.astimezone() + timedelta(days=1, minutes=21)
        assert svc.due(next_day) == "catchup"


def test_api_status_and_candidates(tmp_path: Path) -> None:
    llm = FakeLLM()
    with _client(tmp_path, llm) as c:
        r = c.get("/v1/reflection", headers=H)
        assert r.status_code == 200
        body = r.json()
        assert body["settings"]["enabled"] and body["runs"] == []
        assert c.patch("/v1/reflection/settings", headers=H, json={"x": 1}).status_code == 422
        bad_dir = c.patch("/v1/reflection/settings", headers=H, json={"export_dir": "rel/dir"})
        assert bad_dir.status_code == 422
        assert c.get("/v1/reflection/candidates", headers=H).json()["candidates"] == []
        assert c.delete("/v1/reflection/notes/none", headers=H).status_code == 404
        assert c.get("/v1/reflection", headers={}).status_code in (401, 403)


def test_morning_greeting_may_mention_last_night() -> None:
    from sentinel_core.proactive.composer import describe
    from sentinel_core.proactive.triggers import Candidate

    plain = Candidate("day_start", "k", "proactive_day_start")
    assert "振り返り" not in describe(plain, "00:00")
    with_note = Candidate(
        "day_start", "k", "proactive_day_start", info={"reflection": "紅茶の話をした日。\n2行目"}
    )
    text = describe(with_note, "00:00")
    # 1行目だけ渡し、「触れてもよい」にとどめる(毎朝同じ形にしない)
    assert "紅茶の話をした日。" in text and "2行目" not in text and "かまいません" in text


def test_memory_step_exports_when_folder_is_chosen(tmp_path: Path) -> None:
    """書き出し先を決めてあれば、記憶を片付けたあとに書き出す。失敗しても振り返りは続ける。"""
    with _client(tmp_path, FakeLLM()) as c:
        svc = c.app.state.reflection  # type: ignore[attr-defined]
        svc._clock = _later()
        settings = c.app.state.memory_export.settings  # type: ignore[attr-defined]
        out = tmp_path / "out"
        settings.update({"dir": str(out)})
        _talk(c, [("紅茶を淹れて", GOOD)])
        run = c.portal.call(svc.run, "manual")["run"]  # type: ignore[union-attr]
        assert run["stats"]["memory"]["export"] == 0  # 片付けた時点では、まだ記憶が無い
        assert (out / "README.md").exists()
        # フォルダの場所にファイルがある(書けない)ときも、最後の手順まで進む
        (tmp_path / "file").write_text("", encoding="utf-8")
        settings.update({"dir": str(tmp_path / "file")})
        _talk(c, [("ありがとう", GOOD)])
        again = c.portal.call(svc.run, "manual")["run"]  # type: ignore[union-attr]
        assert again["stats"]["memory"]["export"] == "failed"
        # (同じ日の2回目なので、日記の手順だけは飛ばされる)
        assert again["status"] == "done" and len(again["steps"]) == 6


def test_heavy_memory_work_waits_for_the_night(tmp_path: Path) -> None:
    """関係の推測と自動の整理は昼に行わず、夜の振り返りで1晩に1回だけ行う。"""
    with _client(tmp_path, FakeLLM()) as c:
        state = c.app.state  # type: ignore[attr-defined]
        svc, organizer = state.reflection, state.organizer
        call = c.portal.call  # type: ignore[union-attr]
        svc._clock = _later()
        # テストでは見張りを止めてある(check_seconds: 0)。その間は、夜に任せない
        assert not svc.handles_memory()
        svc._cfg = replace(svc._cfg, check_seconds=60)
        assert svc.handles_memory()
        assert call(organizer.run, "idle") == {"status": "skipped", "reason": "night"}
        # 夜の振り返りの中では動く
        _talk(c, [("紅茶を淹れて", GOOD)])
        run = call(svc.run, "manual")["run"]
        assert run["stats"]["memory"]["organizer"] == "done"
        # 同じ日の2回目は、整理係を動かさない
        _talk(c, [("ありがとう", GOOD)])
        run = call(svc.run, "manual")["run"]
        assert run["stats"]["memory"]["organizer"] == "not_due"
        # 振り返りを切ると、昼に行う(片付ける係がいなくならないように)
        svc.settings.update({"enabled": False})
        assert not svc.handles_memory()
        assert call(organizer.run, "idle")["reason"] == "not_due"  # 「夜に任せる」では断らない


def test_slow_organizer_is_cut_off(tmp_path: Path) -> None:
    """整理が時間の上限を超えたら打ち切り、振り返りの残りへ進む。"""
    with _client(tmp_path, FakeLLM(), extra="  memory_minutes: 0.0005\n") as c:
        state = c.app.state  # type: ignore[attr-defined]
        svc = state.reflection
        svc._clock = _later()

        async def slow(run_id: str, model: str | None) -> dict[str, int]:
            await asyncio.sleep(30)
            return {}

        state.organizer._organize = slow
        _talk(c, [("紅茶を淹れて", GOOD)])
        out = c.portal.call(svc.run, "manual")  # type: ignore[union-attr]
        assert out["status"] == "done"
        assert out["run"]["stats"]["memory"]["organizer"] == "timeout"
        assert not state.organizer.running
