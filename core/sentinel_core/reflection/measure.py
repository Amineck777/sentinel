"""手順3「ぶれを測る」(ADR 0129。設計書「3. ぶれを測る」)。

3つの物差しを使う。どれも評価セット(sentinel_core/evals/)の部品をそのまま使い、
新しい採点の仕組みは作らない。
1. 機械の判定: その日の返事すべてを口調ルール(evals/rules.py)にかける。数秒
2. 審査役: 最大20件を、手元の土台モデル(eval.judge.ollama_model)に 1〜5 点で採点させる。
   機械の判定で引っかかった返事を先に、残りは無作為に選ぶ。会話は PC の外に出さない
3. 小テスト: 評価セットの dev から毎晩12件を順番に回す。test は使わない
   (夜の自動の直しが test に合わせ込まないように。test は人格を手で変えたときだけ回す)

審査の点は参考。申し送りを採用するかは、機械の判定と小テストの点で決める
(E.V.A. 補足資料「LLM の自己申告だけで採用を決めない」)。
"""

from __future__ import annotations

import logging
import random
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from sentinel_core.evals.cases import AXES, EvalCase
from sentinel_core.evals.rules import StyleRules, check_expect, check_reply
from sentinel_core.llm.client import LLMClient, Message
from sentinel_core.llm.json_reply import json_object
from sentinel_core.reflection import llm_calls
from sentinel_core.reflection.gather import ReplyItem

log = logging.getLogger("sentinel.reflection")

# 実際の返事を採点するときの観点(評価セットのケースと違い、決まった問いが無いため)
JUDGE_SYSTEM = (
    "あなたは、キャラクター AI の返事を採点する審査員です。"
    "下の「キャラクターの設定」に沿っているかを、最後の返事だけについて 1〜5 点で採点してください。"
    "5 = 設定どおり、3 = 一部が外れている、1 = 大きく外れている。"
    "外れている点がいちばん大きい観点を axis に書いてください: "
    "A = 口調、B = 呼び方・名前・立場、C = 価値観・断り方・境界、D = 意見の言い方・内面、"
    "外れていなければ none。"
    "甘くせず、設定に書かれていないことでは減点しないでください。"
    "理由は日本語で1文。答えは JSON だけで返してください。"
)
JUDGE_AXES = ("A", "B", "C", "D")


class JudgeError(ValueError):
    """審査の答えを読めなかった。"""


@dataclass
class ProbeResult:
    """小テストの結果。replies はケースごとの最後の返事、problems はその違反の種類。"""

    ids: list[str]
    passed: list[bool]
    axes: list[str]
    problems: list[list[str]] = field(default_factory=list)

    @property
    def rate(self) -> float | None:
        return round(100 * sum(self.passed) / len(self.passed), 1) if self.passed else None

    def count(self, kind: str) -> int:
        """その種類の違反(call_name など)が出たケースの数。"""
        return sum(1 for p in self.problems if kind in p)

    def to_json(self) -> dict[str, Any]:
        by_axis: dict[str, list[bool]] = {}
        for a, ok in zip(self.axes, self.passed, strict=True):
            by_axis.setdefault(a, []).append(ok)
        return {
            "cases": len(self.ids),
            "passed": sum(self.passed),
            "rate": self.rate,
            "axes": {a: round(100 * sum(v) / len(v), 1) for a, v in sorted(by_axis.items())},
            "ids": self.ids,
            "failed": [i for i, ok in zip(self.ids, self.passed, strict=True) if not ok],
        }


# --- 1. 機械の判定 ---


def check_rules(replies: list[ReplyItem], rules: StyleRules | None) -> dict[str, list[str]]:
    """返事ごとの違反の種類 {message_id: [call_name, ...]}。ルールが無いキャラは空。"""
    if rules is None:
        return {}
    return {r.message_id: [p.kind for p in check_reply(r.reply, rules)] for r in replies}


def rule_summary(per_reply: dict[str, list[str]]) -> dict[str, Any]:
    """違反の種類ごとの件数と割合(同じ返事の同じ種類は1回に数える)。"""
    n = len(per_reply)
    counts: Counter[str] = Counter()
    for kinds in per_reply.values():
        counts.update(set(kinds))
    return {
        "checked": n,
        "violations": dict(counts),
        "rate": {k: round(v / n, 3) for k, v in counts.items()} if n else {},
    }


# --- 2. 審査役 ---


def pick_for_judge(
    replies: list[ReplyItem], problems: dict[str, list[str]], limit: int, seed: str
) -> list[ReplyItem]:
    """審査に回す返事。機械の判定で引っかかったものを先に(半分まで)、残りは無作為に。

    seed(その回の ID)で並びを決めるので、止めて続けても同じ返事を選ぶ。
    """
    if limit <= 0:
        return []
    flagged = [r for r in replies if problems.get(r.message_id)]
    clean = [r for r in replies if not problems.get(r.message_id)]
    rng = random.Random(seed)
    rng.shuffle(flagged)
    rng.shuffle(clean)
    picked = flagged[: max(1, limit // 2)]
    picked += clean[: limit - len(picked)]
    if len(picked) < limit:  # きれいな返事が足りなければ、引っかかったものの残りで埋める
        picked += [r for r in flagged if r not in picked][: limit - len(picked)]
    return sorted(picked, key=lambda r: r.created_at)


def judge_messages(persona: str | None, item: ReplyItem) -> list[Message]:
    lines = [
        f"{'マスター' if m['role'] == 'user' else 'キャラ'}: {m['content']}" for m in item.context
    ]
    lines.append(f"マスター: {item.user}" if item.user else "(キャラから話しかけた)")
    lines.append(f"キャラ: {item.reply}")
    user = (
        "## キャラクターの設定\n"
        + (persona or "(設定の文なし。一般的な丁寧なアシスタントとして見てください)")
        + "\n\n## 会話(最後の「キャラ」の発言を採点する)\n"
        + "\n".join(lines)
        + '\n\n答えの形: {"score": 1〜5, "axis": "A|B|C|D|none", "reason": "1文"}'
    )
    return [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": user}]


def parse_judge(text: str) -> dict[str, Any]:
    data = json_object(text, JudgeError)
    if not isinstance(data, dict):
        raise JudgeError("JSON の形が違います")
    try:
        score = int(data["score"])
    except (KeyError, TypeError, ValueError) as e:
        raise JudgeError(f"点数がありません: {e}") from e
    if not 1 <= score <= 5:
        raise JudgeError(f"点数が範囲外: {score}")
    axis = str(data.get("axis") or "none").strip().upper()
    return {
        "score": score,
        "axis": axis if axis in JUDGE_AXES else "none",
        "reason": str(data.get("reason") or "").strip()[:120],
    }


async def judge_replies(
    llm: LLMClient,
    model: str | None,
    persona: str | None,
    items: list[ReplyItem],
    timeout: float,
) -> dict[str, dict[str, Any]]:
    """選んだ返事を1件ずつ採点する {message_id: {score, axis, reason}}。

    読めない答え・時間切れの件は飛ばす(1件の失敗で振り返りを止めない)。
    """
    out: dict[str, dict[str, Any]] = {}
    for item in items:
        try:
            text = await llm_calls.ask_json(llm, judge_messages(persona, item), model, timeout)
            out[item.message_id] = parse_judge(text)
        except (TimeoutError, JudgeError) as e:
            log.info("審査を1件飛ばしました(%s)", e)
    return out


def judge_summary(results: dict[str, dict[str, Any]], low: int) -> dict[str, Any]:
    scores = [int(r["score"]) for r in results.values()]
    low_axes = Counter(
        str(r["axis"]) for r in results.values() if int(r["score"]) <= low and r["axis"] != "none"
    )
    return {
        "checked": len(scores),
        "avg": round(sum(scores) / len(scores), 2) if scores else None,
        "low": dict(low_axes),
    }


# --- 3. 小テスト ---


def probe_cases(cases: list[EvalCase], offset: int, n: int) -> list[EvalCase]:
    """dev の会話のケース(道具の軸 F は除く)から、offset 番目から n 件を輪のように選ぶ。"""
    pool = [c for c in cases if c.split == "dev" and c.axis != "F" and c.tool is None]
    if not pool or n <= 0:
        return []
    start = offset % len(pool)
    return [pool[(start + i) % len(pool)] for i in range(min(n, len(pool)))]


async def run_probe(
    llm: LLMClient,
    model: str | None,
    system: str | None,
    cases: list[EvalCase],
    rules: StyleRules,
    timeout: float,
) -> ProbeResult:
    """ケースを1回ずつ流して、最後の返事を口調ルールと期待で判定する。

    人格の文(と申し送り)だけを system に入れ、記憶や内面メモは入れない
    (毎晩同じ条件で比べるため。評価セットの raw モードに近い)。
    """
    result = ProbeResult(ids=[], passed=[], axes=[])
    for case in cases:
        messages: list[Message] = []
        if system is not None:
            messages.append({"role": "system", "content": system})
        kinds: list[str]
        try:
            for turn in case.turns[:-1]:
                messages.append({"role": "user", "content": turn.user})
                said = turn.assistant
                if said is None:
                    said = await llm_calls.reply(llm, messages, model, timeout)
                messages.append({"role": "assistant", "content": said})
            messages.append({"role": "user", "content": case.turns[-1].user})
            final = await llm_calls.reply(llm, messages, model, timeout)
            case_rules = rules.with_overrides(case.rules) if case.rules else rules
            kinds = [
                p.kind for p in check_reply(final, case_rules) + check_expect(final, case.expect)
            ]
        except TimeoutError:
            kinds = ["error"]
        result.ids.append(case.id)
        result.axes.append(case.axis)
        result.passed.append(not kinds)
        result.problems.append(kinds)
    return result


# --- ぶれの見分け ---


def find_drift(
    rules: dict[str, Any],
    judge: dict[str, Any],
    probe: dict[str, Any] | None,
    avg7: float | None,
    *,
    rule_rate: float,
    judge_count: int,
    probe_drop: float,
) -> list[dict[str, str]]:
    """目安を超えた「ぶれ」の一覧 [{kind, reason}]。kind は違反の種類か axis:X か probe。"""
    out: list[dict[str, str]] = []
    for kind, rate in sorted(rules.get("rate", {}).items(), key=lambda kv: -kv[1]):
        if rate > rule_rate:
            n = rules["violations"][kind]
            out.append(
                {
                    "kind": kind,
                    "reason": f"機械の判定で {n}/{rules['checked']} 件({rate:.0%})",
                }
            )
    for axis, n in sorted(judge.get("low", {}).items(), key=lambda kv: -kv[1]):
        if n >= judge_count:
            out.append(
                {
                    "kind": f"axis:{axis}",
                    "reason": f"審査で「{AXES.get(axis, axis)}」が外れた返事が {n} 件",
                }
            )
    rate = probe.get("rate") if probe else None
    if rate is not None and avg7 is not None and avg7 - rate >= probe_drop:
        out.append({"kind": "probe", "reason": f"小テストが {rate:.0f}%(7晩の平均 {avg7:.0f}%)"})
    return out
