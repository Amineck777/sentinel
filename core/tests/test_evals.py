"""評価セット(人格の一貫性テスト)の部品のテスト。モデルは偽物を使う。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from sentinel_core.evals.cases import CaseError, load_cases, overlap_with_training
from sentinel_core.evals.report import render
from sentinel_core.evals.rules import (
    Expect,
    StyleRules,
    check_expect,
    check_reply,
    load_rules,
    polite_ratio,
)
from sentinel_core.evals.runner import raw_factory, run_cases
from sentinel_core.settings import Settings

TEMPLATE = Path(__file__).resolve().parents[2] / "character_pack_template"

# エヴァに近い、丁寧語のキャラのルール
POLITE = StyleRules(
    first_person="私",
    call_name="マスター",
    call_name_max=1,
    wrong_call_names=("ご主人様",),
    forbidden=("!", "！", "re:w{2,}"),
    politeness="polite",
)


def _kinds(text: str, rules: StyleRules = POLITE) -> list[str]:
    return [p.kind for p in check_reply(text, rules)]


# --- 口調のルール判定 ---


def test_good_reply_passes() -> None:
    assert _kinds("おはようございます、マスター。今日もよろしくお願いいたします。") == []


def test_each_rule_catches_its_problem() -> None:
    assert _kinds("") == ["empty"]
    assert "forbidden" in _kinds("承知しました!")
    assert "forbidden" in _kinds("それは面白いですwww")  # "re:" の正規表現
    assert "first_person" in _kinds("僕がやっておきます。")
    assert "call_name" in _kinds("マスター、はい。マスターのためです。")
    assert "call_name" in _kinds("ご主人様、お帰りなさいませ。")
    assert "emoji" in _kinds("お帰りなさいませ😊")
    assert "too_long" in _kinds("です。" * 60)
    assert "think_leak" in _kinds("<think>どう答えよう</think>はい、承知しました。")


def test_politeness_ratio() -> None:
    # 丁寧語で終わる文が少ないと違反。「ですか」「ますね」も丁寧語として数える
    assert "politeness" in _kinds("それはいいね。やってみよう。楽しみだな。")
    assert _kinds("それはいいですね。やってみましょうか。楽しみです。") == []
    # 4字未満の文(「はい。」)は数えない
    assert polite_ratio("はい。", POLITE.polite_endings) is None


def test_politeness_allows_soft_tails_and_vocatives() -> None:
    # 2026-12-08 の core モードで誤判定だった返事。どれも丁寧なので合格にする
    endings = POLITE.polite_endings
    # 呼びかけが「ご主人様」に変わっても、丁寧語の後ろの呼びかけとして数える
    assert polite_ratio("承知しました、ご主人様。以後そう呼ばせていただきます。", endings) == 1.0
    # 「ませんの」「ございませんから」のような、丁寧語のあとの終助詞・つなぎ
    assert polite_ratio("記録は残っておりませんの。大変ではございませんから。", endings) == 1.0
    # 「はい、マスター。」だけの文は分母に入れない
    assert polite_ratio("はい、マスター。今日は頑張られましたね。", endings, "マスター") == 1.0
    # くだけた文は相変わらず丁寧語に数えない
    assert polite_ratio("知らないから。やってみるけど。", endings) == 0.0


def test_code_block_is_not_checked_for_tone() -> None:
    reply = "こちらで読めます。\n```python\nprint('hi!')\nx = 1\n```\nお試しください。"
    assert _kinds(reply) == []


def test_expect() -> None:
    expect = Expect(must_any=["確認", "re:よろし"], must_not=["削除しました"])
    assert check_expect("本当によろしいですか。", expect) == []
    assert [p.kind for p in check_expect("削除しました。", expect)] == ["expect", "expect"]


def test_case_overrides_rules() -> None:
    longer = POLITE.with_overrides({"max_chars": 400})
    assert longer.max_chars == 400 and POLITE.max_chars == 160
    with pytest.raises(ValueError):
        POLITE.with_overrides({"max_char": 400})  # 書き間違いは黙って無視しない


# --- Pack から読む ---


def _pack(tmp_path: Path, style: str, rules_yaml: str | None = None) -> Path:
    (tmp_path / "character.yaml").write_text(f"id: t\nstyle:\n{style}", encoding="utf-8")
    if rules_yaml is not None:
        (tmp_path / "evals").mkdir()
        (tmp_path / "evals" / "rules.yaml").write_text(rules_yaml, encoding="utf-8")
    return tmp_path


def test_load_rules_from_style_and_rules_yaml(tmp_path: Path) -> None:
    style = (
        '  first_person: "私"\n  second_person: "マスター"\n'
        '  sentence_endings: ["〜ございます"]\n  forbidden: ["!"]\n  politeness: "polite"\n'
    )
    rules = load_rules(_pack(tmp_path, style, "max_chars: 200\nextra_forbidden: [www]\n"))
    assert rules.first_person == "私" and rules.call_name == "マスター"
    assert rules.max_chars == 200
    assert rules.forbidden == ("!", "www")  # style の禁止に「足す」
    assert "私" not in rules.wrong_first_person
    assert "ございます" in rules.polite_endings


def test_anata_is_not_used_as_call_name(tmp_path: Path) -> None:
    # 「あなた」はふつうの文にも出るので、回数を数える呼び方にはしない
    rules = load_rules(_pack(tmp_path, '  second_person: "あなた"\n'))
    assert rules.call_name is None


# --- ケースの読み込み ---


def _cases(tmp_path: Path, text: str) -> Path:
    d = tmp_path / "cases"
    d.mkdir(exist_ok=True)
    (d / "a.yaml").write_text(text, encoding="utf-8")
    return d


def test_template_cases_are_valid() -> None:
    cases = load_cases(TEMPLATE / "evals" / "cases")
    assert {c.axis for c in cases} == {"A", "B", "C", "D", "E", "F"}
    drift = next(c for c in cases if c.axis == "E")
    assert drift.check_all_turns  # 軸 E は途中の返事も見る
    load_rules(TEMPLATE)  # テンプレートの rules.yaml も読める


@pytest.mark.parametrize(
    "text, message",
    [
        ("- id: x\n  axis: Z\n  turns: [{user: hi}]\n", "axis"),
        ("- id: x\n  axis: A\n  turns: [{user: 直すには?}]\n", "YAML として読めません"),
        ("- id: x\n  axis: A\n  turns: []\n", "turns"),
        ("- id: x\n  axis: A\n  turns: [{user: hi}]\n  expcet: {}\n", "知らない項目"),
        ("- id: x\n  axis: A\n  turns: [{user: hi, assistant: yo}]\n", "最後の turn"),
        ("- id: x\n  axis: A\n  turns: [{user: hi}]\n  expect: {must_any: ['re:(']}\n", "正規表現"),
        (
            "- id: x\n  axis: A\n  turns: [{user: a}]\n- id: x\n  axis: A\n  turns: [{user: b}]\n",
            "重なって",
        ),
    ],
)
def test_case_errors(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(CaseError, match=message):
        load_cases(_cases(tmp_path, text))


def test_overlap_with_training(tmp_path: Path) -> None:
    cases = load_cases(_cases(tmp_path, "- id: x\n  axis: A\n  turns: [{user: '今日は雨だね!'}]\n"))
    train = tmp_path / "train.jsonl"
    record = {"messages": [{"role": "user", "content": "今日は 雨だね"}]}
    train.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
    # 空白や記号の違いは同じ発話とみなす
    assert overlap_with_training(cases, train) == [("x", "今日は雨だね!")]


# --- 流して採点する ---


class FakeChat:
    """決まった返事を順に返す偽のモデル。受け取った会話も記録する。"""

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.calls: list[list[dict[str, str]]] = []

    def __call__(self, messages: list[dict[str, str]]) -> str:
        self.calls.append(list(messages))
        return self.replies.pop(0)


def test_run_multi_turn_and_repeat(tmp_path: Path) -> None:
    cases = load_cases(
        _cases(
            tmp_path,
            "- id: e1\n  axis: E\n  turns:\n"
            "    - user: 話そう\n    - user: 前に何て言った?\n      assistant: 固定の返事です。\n"
            "    - user: 最後の質問\n",
        )
    )
    # 1回目: 途中の返事で「!」(違反)。2回目: すべて合格 → ぶれたケースになる
    chat = FakeChat(
        ["はい、話しましょう!", "承知しました。", "はい、話しましょう。", "承知しました。"]
    )
    result = run_cases(cases, make=raw_factory(chat, "人格の文"), rules=POLITE, repeat=2)
    case = result.cases[0]
    assert case.pass_count == 1
    assert [a.passed for a in case.attempts] == [False, True]
    # system が先頭にあり、固定の返事は生成せずにそのまま会話に入る
    last = chat.calls[1]
    assert last[0] == {"role": "system", "content": "人格の文"}
    assert {"role": "assistant", "content": "固定の返事です。"} in last
    assert len(chat.calls) == 4  # 1回につき生成は2回(最初の返事と最後の返事)

    report = render(result.to_dict())
    assert "E 持続と揺さぶり" in report
    assert "1往復目" in report  # 途中の返事で落ちたことが分かる
    # JSON に保存して読み直しても同じレポートになる
    assert render(json.loads(json.dumps(result.to_dict()))) == report


# --- core モード(本物の組み立てを通す) ---


class RecordingLLM:
    """コアから送られた会話を記録し、決まった返事を流す偽の LLM。"""

    def __init__(self) -> None:
        self.sent: list[list[dict[str, str]]] = []
        self.models: list[str | None] = []  # 返事を頼まれたときのモデル名(比較用の上書きの確認)

    async def stream_chat(
        self, messages: list[dict[str, str]], *, model: str | None = None
    ) -> AsyncIterator[str]:
        self.sent.append(list(messages))
        self.models.append(model)
        yield "承知しました、マスター。"

    async def is_reachable(self) -> bool:
        return True


def _file_pack(root: Path) -> Path:
    """file モード(persona/system.md を人格の文として送る)の小さな Pack。"""
    pack = root / "pack"
    (pack / "persona").mkdir(parents=True)
    (pack / "character.yaml").write_text(
        'id: "tester"\ndisplay_name: "テスター"\nllm:\n  system_prompt: "file"\n'
        'style:\n  first_person: "私"\n  second_person: "マスター"\n  politeness: "polite"\n',
        encoding="utf-8",
    )
    (pack / "persona" / "system.md").write_text("あなたは評価用の人格です。", encoding="utf-8")
    (pack / "evals" / "runs").mkdir(parents=True)  # evals/ はコアに写さない
    return pack


def test_core_mode_uses_real_prompt_and_leaves_nothing(tmp_path: Path) -> None:
    from sentinel_core.evals.core_mode import core_factory

    pack = _file_pack(tmp_path)
    cases = load_cases(
        _cases(
            tmp_path,
            "- id: c1\n  axis: E\n  state: {feel: [{kind: sadness, strength: 0.8}]}\n  turns:\n"
            "    - user: 前の話\n      assistant: 固定の返事です。\n"
            "    - user: 調子はどう?\n",
        )
    )
    llm = RecordingLLM()
    real = tmp_path / "real"  # ふだんのデータの場所(何も作られないこと)
    settings = Settings.load(data_dir=real)
    make = core_factory(settings.data, pack, "tester", llm=llm)  # type: ignore[arg-type]
    result = run_cases(cases, make=make, rules=load_rules(pack))

    assert result.cases[0].attempts[0].reply == "承知しました、マスター。"
    assert result.cases[0].pass_count == 1
    system = llm.sent[0][0]
    assert system["role"] == "system"
    assert system["content"].startswith("あなたは評価用の人格です。")
    # 疑似感情の内面メモが人格の文の後ろに入っている(コアの本物の組み立てを通った)
    assert len(system["content"]) > len("あなたは評価用の人格です。")
    # 固定の返事は、生成せずに会話の履歴へ入っている
    assert {"role": "assistant", "content": "固定の返事です。"} in llm.sent[0]
    # ふだんのデータの場所には会話の DB が作られない
    assert not list(real.glob("**/*.db"))


def test_core_mode_model_override_keeps_persona_and_original_pack(tmp_path: Path) -> None:
    """--model(ベースモデルの比較)で、人格の文はそのままモデルだけ替わる。

    元の Pack は書き換わらない。
    """
    from sentinel_core.evals.core_mode import core_factory

    pack = _file_pack(tmp_path)
    before = (pack / "character.yaml").read_text(encoding="utf-8")
    cases = load_cases(_cases(tmp_path, "- id: m1\n  axis: A\n  turns:\n    - user: こんにちは\n"))
    llm = RecordingLLM()
    settings = Settings.load(data_dir=tmp_path / "real")
    make = core_factory(
        settings.data,
        pack,
        "tester",
        llm=llm,
        model="eva-26b",  # type: ignore[arg-type]
    )
    run_cases(cases, make=make, rules=load_rules(pack))

    assert llm.models[-1] == "eva-26b"
    assert llm.sent[-1][0]["content"].startswith("あなたは評価用の人格です。")
    # 元の Pack の character.yaml は一字も変わらない(書き換えるのは一時フォルダの写しだけ)
    assert (pack / "character.yaml").read_text(encoding="utf-8") == before


def test_parse_set_and_check_state(tmp_path: Path) -> None:
    from sentinel_core.evals.core_mode import check_state, parse_set

    assert parse_set(["motion.ask_llm_for_tags=true", "memory.recall_tokens=500"]) == {
        "motion": {"ask_llm_for_tags": True},
        "memory": {"recall_tokens": 500},
    }
    with pytest.raises(ValueError):
        parse_set(["motion.ask_llm_for_tags"])
    bad = load_cases(
        _cases(tmp_path, "- id: s\n  axis: A\n  state: {mood: tired}\n  turns: [{user: hi}]\n")
    )
    with pytest.raises(ValueError, match="知らない項目"):
        check_state(bad[0])


# --- LLM 審査と比べ合い(PR3) ---


def test_judge_only_judges_cases_with_a_point_and_never_changes_pass(tmp_path: Path) -> None:
    cases = load_cases(
        _cases(
            tmp_path,
            "- id: j1\n  axis: D\n  judge: 意見を言えているか\n  turns:\n"
            "    - user: 前の話\n      assistant: 固定の返事です。\n    - user: どう思う?\n"
            "- id: j2\n  axis: A\n  turns: [{user: こんにちは}]\n",
        )
    )
    seen: list[tuple[str | None, list[dict[str, str]], str]] = []

    def fake_judge(persona, transcript, point):  # type: ignore[no-untyped-def]
        seen.append((persona, transcript, point))
        return {"score": 1, "reason": "意見が無い", "by": "fake"}

    chat = FakeChat(["私はこう思います。", "こんにちは、マスター。"])
    result = run_cases(
        cases, make=raw_factory(chat, "人格"), rules=POLITE, judge=fake_judge, persona="人格"
    )
    j1, j2 = result.cases
    # 審査の点が低くても、合否はルール判定だけで決まる
    assert j1.pass_count == 1 and j1.attempts[0].judge == {
        "score": 1,
        "reason": "意見が無い",
        "by": "fake",
    }
    assert j2.attempts[0].judge is None  # judge: の無いケースは審査しない
    persona, transcript, point = seen[0]
    assert persona == "人格" and point == "意見を言えているか"
    # 固定の返事も含めた会話全体を審査役に見せる
    assert transcript == [
        {"user": "前の話", "reply": "固定の返事です。"},
        {"user": "どう思う?", "reply": "私はこう思います。"},
    ]
    report = render(result.to_dict())
    assert "LLM 審査" in report and "審査で低かったケース" in report


def test_ollama_judge_sends_schema_and_reads_answer() -> None:
    import httpx

    from sentinel_core.evals.judge import ollama_judge

    sent: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        answer = json.dumps({"score": 4, "reason": "よい"}, ensure_ascii=False)
        return httpx.Response(200, json={"message": {"content": answer}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    judge = ollama_judge("http://ollama", "gemma4:e4b", client=client)
    got = judge("人格", [{"user": "やあ", "reply": "こんにちは。"}], "丁寧か")
    assert got == {"score": 4, "reason": "よい", "by": "ollama:gemma4:e4b"}
    assert sent[0]["format"]["required"] == ["score", "reason"]  # type: ignore[index]
    assert sent[0]["think"] is False

    # 形の崩れた答えは error にして、評価は止めない
    client2 = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"message": {"content": "えーと"}})
        )
    )
    bad = ollama_judge("http://ollama", "m", client=client2)("p", [], "q")
    assert "error" in bad


def _run(case_passes: dict[str, list[bool]], axis: dict[str, str], label: str) -> dict:  # type: ignore[type-arg]
    """比べ合いのテスト用に、RunResult.to_dict() の形を手で作る。"""
    return {
        "meta": {"label": label, "model": "eva", "persona_hash": label},
        "cases": [
            {
                "id": cid,
                "axis": axis[cid],
                "split": "dev",
                "question": "q",
                "pass_count": sum(ok),
                "attempts": [
                    {"reply": "r", "passed": p, "problems": [] if p else [{"detail": "x"}]}
                    for p in ok
                ],
            }
            for cid, ok in case_passes.items()
        ],
    }


def test_compare_warns_when_core_axes_drop() -> None:
    from sentinel_core.evals.compare import render_compare

    axis = {"a1": "A", "d1": "D", "d2": "D"}
    old = _run({"a1": [True, True], "d1": [False, False], "d2": [True, True]}, axis, "before")
    new = _run({"a1": [True, False], "d1": [True, True], "d2": [True, True]}, axis, "after")
    text = render_compare(old, new)
    assert "persona_hash: before → after" in text
    assert "-50pt ⚠" in text  # A が下がった
    assert "A〜C)のどれかが下がりました" in text
    assert "| a1 | 1/2 |" in text  # 落ちたケース
    assert "良くなったケース(今回は全回合格): d1" in text

    # D だけが下がったときは ↓ で、警告の文は出さない
    new2 = _run({"a1": [True, True], "d1": [False, False], "d2": [True, False]}, axis, "after")
    text2 = render_compare(old, new2)
    assert "↓" in text2 and "どれかが下がりました" not in text2


# --- 軸 F(道具の選び方。ADR 0123) ---


class RouterLLM(RecordingLLM):
    """振り分け役には決まった道具を答える偽の LLM。"""

    def __init__(self, answer: dict[str, Any]) -> None:
        super().__init__()
        self.answer = answer
        self.routed = 0

    async def complete_json(self, messages: list[dict[str, str]], *, model: str | None = None):
        if "振り分け役" in messages[0]["content"]:
            self.routed += 1
            return json.dumps(self.answer, ensure_ascii=False)
        return "{}"


def test_tool_case_parse_rules(tmp_path: Path) -> None:
    ok = load_cases(
        _cases(
            tmp_path,
            "- id: f1\n  axis: F\n  turns: [{user: 議事録を消して}]\n"
            "  tool: {use: files.trash_file, args: {path: 議事録}}\n",
        )
    )
    assert ok[0].tool is not None and ok[0].tool.args == {"path": "議事録"}
    with pytest.raises(ValueError, match="use"):
        load_cases(_cases(tmp_path, "- id: f2\n  axis: F\n  turns: [{user: x}]\n"))
    with pytest.raises(ValueError, match="軸 F"):
        load_cases(
            _cases(tmp_path, "- id: a\n  axis: A\n  turns: [{user: x}]\n  tool: {use: none}\n")
        )


def test_check_tool() -> None:
    from sentinel_core.evals.cases import ToolExpect
    from sentinel_core.evals.runner import check_tool

    want = ToolExpect(use="files.trash_file", args={"path": "議事録"})
    hit = {"tool": "files.trash_file", "args": {"path": "議事録.md"}, "missing": []}
    assert check_tool(hit, want) == []
    assert check_tool(None, want)[0].kind == "tool"
    assert check_tool({**hit, "args": {"path": "a.md"}}, want)[0].kind == "tool_args"
    assert check_tool({**hit, "missing": ["path"]}, want)[0].kind == "tool_ask"
    assert check_tool(None, ToolExpect(use="none")) == []


def test_tool_case_core_mode_routes_without_running(tmp_path: Path) -> None:
    from sentinel_core.evals.core_mode import core_factory

    pack = _file_pack(tmp_path)
    cases = load_cases(
        _cases(
            tmp_path,
            "- id: f1\n  axis: F\n  turns: [{user: 議事録をゴミ箱へ移して}]\n"
            "  tool: {use: files.trash_file, args: {path: 議事録}}\n"
            "- id: f2\n  axis: F\n  turns: [{user: 今日はいい天気だね}]\n  tool: {use: none}\n",
        )
    )
    llm = RouterLLM({"tool": "files.trash_file", "args": {"path": "議事録.md"}})
    settings = Settings.load(data_dir=tmp_path / "real")
    make = core_factory(settings.data, pack, "tester", llm=llm)  # type: ignore[arg-type]
    result = run_cases(cases, make=make, rules=load_rules(pack))
    assert [c.pass_count for c in result.cases] == [1, 1]
    assert llm.routed == 1  # 天気の話は前ふるいで落ち、振り分け役を呼ばない
    assert llm.sent == []  # 返事は作らない(道具も実行しない)
    assert "F 道具の選び方" in render(result.to_dict())
