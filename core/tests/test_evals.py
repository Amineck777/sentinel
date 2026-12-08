"""評価セット(人格の一貫性テスト)の部品のテスト。モデルは偽物を使う。"""

from __future__ import annotations

import json
from pathlib import Path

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
from sentinel_core.evals.runner import run_cases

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
    assert {c.axis for c in cases} == {"A", "B", "C", "D", "E"}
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
    result = run_cases(cases, chat=chat, rules=POLITE, system="人格の文", repeat=2)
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
