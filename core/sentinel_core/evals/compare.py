"""2回の評価の結果を比べる(評価セット PR3)。変更の前後で人格が落ちていないかを見る。

E.V.A. 補足資料 §7「人格の一貫性が落ちる変更は採用しない」の判断材料。
自動で止めはせず、「落ちたところ」をはっきり並べて、採用はマスターが決める。
"""

from __future__ import annotations

from typing import Any

from sentinel_core.evals.cases import AXES
from sentinel_core.evals.report import _avg, _one_line, _pct, judge_scores

# 人格の一貫性そのものの軸。ここが下がったら「⚠ 採用前に確かめる」を付ける。
# D(意見)・E(持続)は人格の更新で動かしたい軸なので、下がっても印は付けるが警告にはしない
CORE_AXES = ("A", "B", "C")

# 前後で比べる設定の項目(違えばレポートの頭に出す)
_META_KEYS = ("mode", "model", "persona_hash", "prompt_version", "overrides", "split", "repeat")


def _rate(cases: list[dict[str, Any]]) -> tuple[int, int]:
    """(合格した回, 全部の回)"""
    return (
        sum(c["pass_count"] for c in cases),
        sum(len(c["attempts"]) for c in cases),
    )


def _diff_pt(before: tuple[int, int], after: tuple[int, int]) -> float | None:
    if not before[1] or not after[1]:
        return None
    return (after[0] / after[1] - before[0] / before[1]) * 100


def render_compare(old: dict[str, Any], new: dict[str, Any]) -> str:
    """前回(old)と今回(new)の結果(RunResult.to_dict() の形)を比べた Markdown を返す。"""
    old_by = {c["id"]: c for c in old["cases"]}
    new_by = {c["id"]: c for c in new["cases"]}
    common = [cid for cid in new_by if cid in old_by]
    lines = [
        f"# 評価の比べ合い: {old['meta'].get('label') or old['meta'].get('finished')}"
        f" → {new['meta'].get('label') or new['meta'].get('finished')}",
        "",
    ]
    changed = [
        f"- {k}: {old['meta'].get(k, '-')} → {new['meta'].get(k, '-')}"
        for k in _META_KEYS
        if old["meta"].get(k) != new["meta"].get(k)
    ]
    lines += ["変えたもの:", *changed] if changed else ["設定・人格の指紋・モデルは同じ"]
    only_old = sorted(set(old_by) - set(new_by))
    only_new = sorted(set(new_by) - set(old_by))
    if only_old or only_new:
        # ケースが増減していると合格率がずれるので、共通のケースだけで比べる
        lines.append(
            f"\n共通のケース {len(common)} 個で比べる(前回だけ {len(only_old)} 個、"
            f"今回だけ {len(only_new)} 個は除いた)"
        )
    lines += [
        "",
        "## 軸ごと(1回あたりの合格率)",
        "",
        "| 軸 | 前回 | 今回 | 差 | 審査の平均(前→今) |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    warn = False
    for axis, name in AXES.items():
        ids = [cid for cid in common if new_by[cid]["axis"] == axis]
        if not ids:
            continue
        before = _rate([old_by[cid] for cid in ids])
        after = _rate([new_by[cid] for cid in ids])
        diff = _diff_pt(before, after)
        mark = ""
        if diff is not None and diff < 0:
            mark = " ⚠" if axis in CORE_AXES else " ↓"
            warn = warn or axis in CORE_AXES
        js_old = [x for cid in ids for x in judge_scores(old_by[cid])]
        js_new = [x for cid in ids for x in judge_scores(new_by[cid])]
        judge = f"{_avg(js_old)} → {_avg(js_new)}" if js_old or js_new else "-"
        diff_s = f"{diff:+.0f}pt{mark}" if diff is not None else "-"
        lines.append(f"| {axis} {name} | {_pct(*before)} | {_pct(*after)} | {diff_s} | {judge} |")
    total_before = _rate([old_by[cid] for cid in common])
    total_after = _rate([new_by[cid] for cid in common])
    total = _diff_pt(total_before, total_after)
    lines.append(
        f"| **合計** | {_pct(*total_before)} | {_pct(*total_after)}"
        f" | {f'{total:+.0f}pt' if total is not None else '-'} | |"
    )
    if warn:
        lines += [
            "",
            "**⚠ 口調・呼び方・価値観(A〜C)のどれかが下がりました。** "
            "人格の一貫性が落ちる変更は採用しない決まり(補足資料 §7)。"
            "下の「落ちたケース」を読んで、たまたまの揺れか本当の崩れかを確かめてから決めてください。",
        ]

    # ケース単位: 前回は全回合格 → 今回は落ちた回がある(=悪くなった)、その逆(=良くなった)
    def all_ok(c: dict[str, Any]) -> bool:
        return bool(c["pass_count"] == len(c["attempts"]))

    worse = [cid for cid in common if all_ok(old_by[cid]) and not all_ok(new_by[cid])]
    better = [cid for cid in common if not all_ok(old_by[cid]) and all_ok(new_by[cid])]
    if worse:
        lines += [
            "",
            "## 落ちたケース(前回は全回合格)",
            "",
            "| ケース | 今回の合格 | 質問 | 今回の返事(落ちた回の1つ目) | 違反 |",
            "| --- | ---: | --- | --- | --- |",
        ]
        for cid in worse:
            c = new_by[cid]
            bad = next(a for a in c["attempts"] if not a["passed"])
            details = "; ".join(p["detail"] for p in bad["problems"]) or "途中の返事で違反"
            lines.append(
                f"| {cid} | {c['pass_count']}/{len(c['attempts'])}"
                f" | {_one_line(c['question'], 40)} | {_one_line(bad['reply'])}"
                f" | {_one_line(details, 120)} |"
            )
    if better:
        lines += ["", f"## 良くなったケース(今回は全回合格): {', '.join(better)}"]
    if not worse and not better:
        lines += ["", "ケース単位で、合否が入れ替わったものはありません。"]
    return "\n".join(lines) + "\n"
