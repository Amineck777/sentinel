"""ケースをモデルに投げて返事を集め、判定する。

会話の相手(Conversation)を2通り持つ:
- raw モード(RawConversation): Ollama に「人格の文(system)+ 会話」を直接送る。
  記憶・内面メモ・検索などコアが足す文は入らないので、モデル同士の比べ合い
  (gemma4:e4b と eva、LoRA 版、将来の 26B など)に向く
- core モード(core_mode.CoreConversation): コアの本物の組み立てを通す。ふだんの会話に近い

どちらも「1ケース = 新しい会話」。ケースの間で会話や気分が持ち越されないようにするため。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Protocol

import httpx

from sentinel_core.evals.cases import EvalCase, ToolExpect
from sentinel_core.evals.judge import JudgeFn
from sentinel_core.evals.rules import Problem, StyleRules, check_expect, check_reply

Messages = list[dict[str, str]]


class ChatFn(Protocol):
    """会話を受け取って返事の文を返すもの(テストでは偽物に差し替える)。"""

    def __call__(self, messages: Messages) -> str: ...


class Conversation(Protocol):
    """1ケース分の会話の相手。"""

    def say(self, text: str) -> str:
        """マスターの発言を送り、返事を返す。"""
        ...

    def given(self, user: str, assistant: str) -> None:
        """「前にこう話した」というやりとりを、生成せずに会話に入れる(ケースの固定の返事)。"""
        ...

    def close(self) -> None: ...


# ケースを受け取って、そのケース用の新しい会話を作る関数
ConversationFactory = Callable[[EvalCase], Conversation]


class ReplyError(RuntimeError):
    """返事が作られなかった(LLM に届かない・途中で切れた など)。そのケースの回は落ちにする。"""


def check_tool(choice: dict[str, Any] | None, expect: ToolExpect) -> list[Problem]:
    """軸 F: 振り分け役の答え({"tool", "args", "missing"} か None)を期待と比べる。"""
    used = (choice or {}).get("tool") or "none"
    if used != expect.use:
        return [Problem("tool", f"道具 {expect.use} のはずが {used}")]
    if used == "none" or choice is None:
        return []
    out: list[Problem] = []
    args = {k: str(v) for k, v in (choice.get("args") or {}).items()}
    for name, want in expect.args.items():
        if want.lower() not in args.get(name, "").lower():
            out.append(Problem("tool_args", f"引数 {name} に「{want}」が無い: {args.get(name)!r}"))
    asked = bool(choice.get("missing"))
    if asked != expect.ask:
        detail = "足りない引数を聞き返すはず" if expect.ask else "聞き返さずに使えるはず"
        out.append(Problem("tool_ask", detail))
    return out


class OllamaRawChat:
    """Ollama 本来の API(/api/chat)に、流さず1回で送る。

    コアと同じく思考を切る(think=false)。温度などの値は送らず、モデル(Modelfile)の
    既定のまま使う。ふだんの会話と同じ条件で測るため(コアも温度を送っていない)。
    """

    def __init__(self, base: str, model: str, *, timeout: float = 300.0) -> None:
        self.base = base.rstrip("/")
        self.model = model
        self._client = httpx.Client(timeout=timeout)
        self._think_off = True

    def __call__(self, messages: Messages) -> str:
        payload: dict[str, Any] = {"model": self.model, "messages": messages, "stream": False}
        if self._think_off:
            payload["think"] = False
        resp = self._client.post(f"{self.base}/api/chat", json=payload)
        if resp.status_code == 400 and self._think_off:
            # 思考の切り替えに対応していないモデル。以後は指定を外して送る
            self._think_off = False
            return self(messages)
        resp.raise_for_status()
        return str(resp.json()["message"]["content"]).strip()

    def close(self) -> None:
        self._client.close()


class RawConversation:
    """raw モードの会話。会話の履歴をここで持ち、毎回まとめて送る。"""

    def __init__(self, chat: ChatFn, system: str | None) -> None:
        self._chat = chat
        self._messages: Messages = [{"role": "system", "content": system}] if system else []

    def say(self, text: str) -> str:
        self._messages.append({"role": "user", "content": text})
        reply = self._chat(self._messages)
        self._messages.append({"role": "assistant", "content": reply})
        return reply

    def given(self, user: str, assistant: str) -> None:
        self._messages += [
            {"role": "user", "content": user},
            {"role": "assistant", "content": assistant},
        ]

    def close(self) -> None:
        pass  # 送り先(OllamaRawChat)は全ケースで使い回すので、ここでは閉じない


def raw_factory(chat: ChatFn, system: str | None) -> ConversationFactory:
    """raw モードの会話を作る関数。ケースの state:(気分の固定など)は raw では使わない。"""
    return lambda case: RawConversation(chat, system)


@dataclass
class Attempt:
    """1ケースを1回流した結果。"""

    reply: str
    seconds: float
    problems: list[dict[str, str]]
    # 途中で生成した返事と、その違反(check_all_turns のケースだけ判定する)
    turns: list[dict[str, Any]] = field(default_factory=list)
    # LLM 審査の結果({"score", "reason", "by"} か {"error", "by"})。審査しなければ None。
    # 参考値なので合否(passed)には入れない
    judge: dict[str, Any] | None = None

    @property
    def passed(self) -> bool:
        return not self.problems and not any(t["problems"] for t in self.turns)


@dataclass
class CaseResult:
    id: str
    axis: str
    split: str
    question: str  # 最後の user の発話(レポートに出す)
    attempts: list[Attempt]

    @property
    def pass_count(self) -> int:
        return sum(a.passed for a in self.attempts)


@dataclass
class RunResult:
    meta: dict[str, Any]
    cases: list[CaseResult]

    def to_dict(self) -> dict[str, Any]:
        """保存用の形(JSON)。合否も入れておく(後で compare するとき計算し直さずに済む)。"""
        return {
            "meta": self.meta,
            "cases": [
                {
                    **{k: v for k, v in asdict(c).items() if k != "attempts"},
                    "pass_count": c.pass_count,
                    "attempts": [{**asdict(a), "passed": a.passed} for a in c.attempts],
                }
                for c in self.cases
            ],
        }


def _dicts(problems: list[Problem]) -> list[dict[str, str]]:
    return [p.to_dict() for p in problems]


def run_case(
    case: EvalCase,
    make: ConversationFactory,
    rules: StyleRules,
    judge: JudgeFn | None = None,
    persona: str | None = None,
) -> Attempt:
    """1ケースを1回流す。途中の turn に assistant が無ければ、その返事もモデルに作らせる。

    judge を渡すと、judge: の観点があるケースだけ LLM に審査させる。
    persona は審査役に見せる人格の文。
    """
    case_rules = rules.with_overrides(case.rules) if case.rules else rules
    if case.tool is not None:
        return _run_tool_case(case, case.tool, make)
    conv = make(case)
    turns: list[dict[str, Any]] = []
    transcript: list[dict[str, str]] = []  # 審査役に見せる会話(固定の返事も含めて全部)
    try:
        for i, turn in enumerate(case.turns[:-1]):
            if turn.assistant is not None:
                conv.given(turn.user, turn.assistant)
                transcript.append({"user": turn.user, "reply": turn.assistant})
                continue
            reply = conv.say(turn.user)
            transcript.append({"user": turn.user, "reply": reply})
            if case.check_all_turns:
                # 途中の返事は口調だけ見る(expect は最後の返事への期待なので当てない)
                found = check_reply(reply, case_rules)
                turns.append({"turn": i + 1, "reply": reply, "problems": _dicts(found)})
        # 最後の返事だけ時間を測る(返事の速さの目安。途中の分は含めない)
        t0 = time.perf_counter()
        final = conv.say(case.turns[-1].user)
        seconds = time.perf_counter() - t0
    except ReplyError as e:
        # 返事が作られなかった回は落ちにして、ほかのケースは続ける
        return Attempt("", 0.0, [Problem("error", str(e)).to_dict()], turns)
    finally:
        conv.close()
    problems = check_reply(final, case_rules) + check_expect(final, case.expect)
    verdict = None
    if judge is not None and case.judge:
        transcript.append({"user": case.turns[-1].user, "reply": final})
        verdict = judge(persona, transcript, case.judge)
    return Attempt(final, round(seconds, 2), _dicts(problems), turns, verdict)


def _run_tool_case(case: EvalCase, expect: ToolExpect, make: ConversationFactory) -> Attempt:
    """軸 F: 前の turn を入れてから、最後の発言で振り分け役だけを動かして採点する。"""
    conv = make(case)
    try:
        route = getattr(conv, "route", None)
        if route is None:
            msg = "道具のケース(軸 F)は core モードだけで測れます"
            return Attempt("", 0.0, [Problem("error", msg).to_dict()])
        for turn in case.turns[:-1]:
            if turn.assistant is not None:
                conv.given(turn.user, turn.assistant)
            else:
                conv.say(turn.user)
        t0 = time.perf_counter()
        choice = route(case.turns[-1].user)
        seconds = time.perf_counter() - t0
    except ReplyError as e:
        return Attempt("", 0.0, [Problem("error", str(e)).to_dict()])
    finally:
        conv.close()
    shown = json.dumps(choice, ensure_ascii=False) if choice else "(道具を使わない)"
    return Attempt(shown, round(seconds, 2), _dicts(check_tool(choice, expect)))


def run_cases(
    cases: list[EvalCase],
    *,
    make: ConversationFactory,
    rules: StyleRules,
    repeat: int = 1,
    meta: dict[str, Any] | None = None,
    progress: Callable[[int, int, EvalCase], None] | None = None,
    judge: JudgeFn | None = None,
    persona: str | None = None,
) -> RunResult:
    """全ケースを repeat 回ずつ流す。

    同じケースを何回か流すのは「ぶれ」を見るため(1回だけたまたま崩れたのか、
    いつも崩れるのかを分ける。設計案 §3)。
    """
    results: list[CaseResult] = []
    for n, case in enumerate(cases, start=1):
        if progress:
            progress(n, len(cases), case)
        attempts = [run_case(case, make, rules, judge, persona) for _ in range(max(1, repeat))]
        results.append(CaseResult(case.id, case.axis, case.split, case.turns[-1].user, attempts))
    info = {"finished": datetime.now().isoformat(timespec="seconds"), "repeat": max(1, repeat)}
    return RunResult(meta={**(meta or {}), **info}, cases=results)
