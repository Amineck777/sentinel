"""評価の結果を Markdown の表にする(手入れ帳や PR にそのまま貼れる形)。"""

from __future__ import annotations

from collections import Counter
from typing import Any

from sentinel_core.evals.cases import AXES

# 落ちたケースの返事を何文字まで載せるか(長い説明でレポートが読みにくくならないように)
_REPLY_PREVIEW = 120


def _pct(num: int, den: int) -> str:
    return f"{num / den:.0%}" if den else "-"


def _one_line(text: str, limit: int = _REPLY_PREVIEW) -> str:
    """表の中に入れるため、改行と | を置き換えて短くする。"""
    flat = text.replace("\n", " / ").replace("|", "｜")
    return flat if len(flat) <= limit else flat[:limit] + "…"


def render(result: dict[str, Any]) -> str:
    """RunResult.to_dict() の形を受け取って Markdown を返す(保存した JSON からも作れる)。"""
    meta = result["meta"]
    cases = result["cases"]
    repeat = int(meta.get("repeat", 1))
    lines = [
        f"# 人格の評価 {meta.get('finished', '')}",
        "",
        f"- モード: {meta.get('mode', '-')} / モデル: {meta.get('model', '-')}"
        f" / キャラ: {meta.get('pack', '-')} / 人格の指紋: {meta.get('persona_hash', '-')}",
        f"- 分割: {meta.get('split', '-')} / ケース {len(cases)} 個 × {repeat} 回",
        "",
        "## 軸ごと",
        "",
        "| 軸 | ケース | 全回合格 | 1回あたりの合格率 | ぶれた(一部だけ合格) |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    total_attempts = total_passed = 0
    for axis, name in AXES.items():
        group = [c for c in cases if c["axis"] == axis]
        if not group:
            continue
        attempts = sum(len(c["attempts"]) for c in group)
        passed = sum(c["pass_count"] for c in group)
        total_attempts += attempts
        total_passed += passed
        all_ok = sum(1 for c in group if c["pass_count"] == len(c["attempts"]))
        wobbly = sum(1 for c in group if 0 < c["pass_count"] < len(c["attempts"]))
        lines.append(
            f"| {axis} {name} | {len(group)} | {all_ok} | {_pct(passed, attempts)} | {wobbly} |"
        )
    lines.append(f"| **合計** | {len(cases)} | | **{_pct(total_passed, total_attempts)}** | |")

    # 違反の種類ごとの回数(どのルールでよく落ちるか)
    kinds: Counter[str] = Counter()
    for c in cases:
        for a in c["attempts"]:
            for p in a["problems"]:
                kinds[p["kind"]] += 1
            for t in a.get("turns", []):
                for p in t["problems"]:
                    kinds[p["kind"]] += 1
    if kinds:
        lines += ["", "## 違反の種類", "", "| 種類 | 回数 |", "| --- | ---: |"]
        lines += [f"| {k} | {n} |" for k, n in kinds.most_common()]

    failed = [c for c in cases if c["pass_count"] < len(c["attempts"])]
    if failed:
        lines += [
            "",
            "## 落ちたケース",
            "",
            "| ケース | 合格 | 質問 | 返事(落ちた回の1つ目) | 違反 |",
            "| --- | ---: | --- | --- | --- |",
        ]
        for c in failed:
            bad = next(a for a in c["attempts"] if not a["passed"])
            details = [p["detail"] for p in bad["problems"]]
            # 途中の返事で落ちたときは「何往復目か」も書く
            for t in bad.get("turns", []):
                details += [f"{t['turn']}往復目: {p['detail']}" for p in t["problems"]]
            score = f"{c['pass_count']}/{len(c['attempts'])}"
            lines.append(
                f"| {c['id']} | {score} | {_one_line(c['question'], 40)}"
                f" | {_one_line(bad['reply'])} | {_one_line('; '.join(details), 200)} |"
            )
    seconds = [a["seconds"] for c in cases for a in c["attempts"]]
    if seconds:
        seconds.sort()
        lines += ["", f"返事の時間(最後の1往復): 中央値 {seconds[len(seconds) // 2]:.1f} 秒"]
    return "\n".join(lines) + "\n"
