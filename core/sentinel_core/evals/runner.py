"""ケースをモデルに投げて返事を集め、判定する。

PR1 は raw モードだけ: Ollama に「人格の文(system)+ 会話」を直接送る。
記憶・内面メモ・検索などコアが足す文は入らないので、モデル同士の比べ合い
(gemma4:e4b と eva、LoRA 版、将来の 26B など)に向く。
コアの本物の組み立てを通す core モードは PR2 で足す。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Protocol

import httpx

from sentinel_core.evals.cases import EvalCase
from sentinel_core.evals.rules import Problem, StyleRules, check_expect, check_reply

Messages = list[dict[str, str]]


class ChatFn(Protocol):
    """会話を受け取って返事の文を返すもの(テストでは偽物に差し替える)。"""

    def __call__(self, messages: Messages) -> str: ...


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


@dataclass
class Attempt:
    """1ケースを1回流した結果。"""

    reply: str
    seconds: float
    problems: list[dict[str, str]]
    # 途中で生成した返事と、その違反(check_all_turns のケースだけ判定する)
    turns: list[dict[str, Any]] = field(default_factory=list)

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


def _judge(text: str, rules: StyleRules, case: EvalCase) -> list[Problem]:
    return check_reply(text, rules) + check_expect(text, case.expect)


def run_case(case: EvalCase, base_messages: Messages, chat: ChatFn, rules: StyleRules) -> Attempt:
    """1ケースを1回流す。途中の turn に assistant が無ければ、その返事もモデルに作らせる。"""
    case_rules = rules.with_overrides(case.rules) if case.rules else rules
    messages = list(base_messages)
    turns: list[dict[str, Any]] = []
    for i, turn in enumerate(case.turns[:-1]):
        messages.append({"role": "user", "content": turn.user})
        if turn.assistant is not None:
            reply = turn.assistant
        else:
            reply = chat(messages)
            if case.check_all_turns:
                # 途中の返事は口調だけ見る(expect は最後の返事への期待なので当てない)
                found = check_reply(reply, case_rules)
                turns.append({"turn": i + 1, "reply": reply, "problems": _dicts(found)})
        messages.append({"role": "assistant", "content": reply})
    # 最後の返事だけ時間を測る(返事の速さの目安。途中の分は含めない)
    messages.append({"role": "user", "content": case.turns[-1].user})
    t_last = time.perf_counter()
    final = chat(messages)
    seconds = time.perf_counter() - t_last
    return Attempt(
        reply=final,
        seconds=round(seconds, 2),
        problems=_dicts(_judge(final, case_rules, case)),
        turns=turns,
    )


def _dicts(problems: list[Problem]) -> list[dict[str, str]]:
    return [p.to_dict() for p in problems]


def run_cases(
    cases: list[EvalCase],
    *,
    chat: ChatFn,
    rules: StyleRules,
    system: str | None,
    repeat: int = 1,
    meta: dict[str, Any] | None = None,
    progress: Callable[[int, int, EvalCase], None] | None = None,
) -> RunResult:
    """全ケースを repeat 回ずつ流す。

    同じケースを何回か流すのは「ぶれ」を見るため(1回だけたまたま崩れたのか、
    いつも崩れるのかを分ける。設計案 §3)。
    """
    base: Messages = [{"role": "system", "content": system}] if system else []
    results: list[CaseResult] = []
    for n, case in enumerate(cases, start=1):
        if progress:
            progress(n, len(cases), case)
        attempts = [run_case(case, base, chat, rules) for _ in range(max(1, repeat))]
        results.append(CaseResult(case.id, case.axis, case.split, case.turns[-1].user, attempts))
    info = {"finished": datetime.now().isoformat(timespec="seconds"), "repeat": max(1, repeat)}
    return RunResult(meta={**(meta or {}), **info}, cases=results)
