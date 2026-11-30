"""疑似感情のシミュレーター(ADR 0118 §8、学習ノート 18)。

「1日の筋書き」を流して、体の層(ホルモン7つと PAD)が時間でどう動くかを表(CSV)とグラフ(PNG)に出す。
実機と同じ計算(core/sentinel_core/emotion/body.py)を使うので、数値を調整するときの試し台になる。

使い方(Windows の例。1行ずつ):
    core\\.venv\\Scripts\\python.exe scripts\\affect_sim.py
    core\\.venv\\Scripts\\python.exe scripts\\affect_sim.py --out sim.csv --png sim.png
    core\\.venv\\Scripts\\python.exe scripts\\affect_sim.py --scenario my_day.json --png sim.png

- --scenario を省くと、組み込みの筋書き
  (2日分。朝の挨拶、昼に褒められる、夕方の小さなストレス、夜更かし、翌日)
- --png は matplotlib があるときだけ
  (無ければ `core\\.venv\\Scripts\\python.exe -m pip install matplotlib`)
- --pack で Pack の character.yaml を渡すと、その affect: 欄(性格)で計算する

筋書きの JSON:
    {"start": "2026-12-01T06:00", "hours": 48, "step_minutes": 10,
     "events": [
       {"day": 0, "time": "07:10", "type": "talk", "minutes": 20},
       {"day": 0, "time": "12:30", "type": "pulse", "hormone": "dopamine", "amount": 0.3}
     ]}
    - talk: その間1分ごとに会話した扱い(睡眠圧がたまり、眠りが途切れる)
    - pulse: ホルモンの上げ下げ(PR2 からは気持ちが出す分を、ここでは手で書く)
    - 時刻はこの PC の時間帯で読む
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

# リポジトリの core/ を import できるようにする(core を pip install していなくても動くように)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))

from sentinel_core.emotion import body  # noqa: E402

# 組み込みの筋書き。数値を変えたら、まずこれで線の形を見る
BUILTIN: dict[str, Any] = {
    "start": None,  # None なら「今日の 6:00」から
    "hours": 48,
    "step_minutes": 10,
    "events": [
        {"day": 0, "time": "07:10", "type": "talk", "minutes": 15},  # 朝の挨拶
        {"day": 0, "time": "12:30", "type": "talk", "minutes": 20},
        # 昼に褒められた
        {"day": 0, "time": "12:40", "type": "pulse", "hormone": "dopamine", "amount": 0.3},
        {"day": 0, "time": "12:40", "type": "pulse", "hormone": "oxytocin", "amount": 0.2},
        {"day": 0, "time": "18:00", "type": "talk", "minutes": 30},
        # 夕方の小さなストレス
        {"day": 0, "time": "18:10", "type": "pulse", "hormone": "cortisol", "amount": 0.25},
        {"day": 0, "time": "18:10", "type": "pulse", "hormone": "noradrenaline", "amount": 0.3},
        {"day": 0, "time": "22:00", "type": "talk", "minutes": 210},  # 夜更かし(〜1:30)
        {"day": 1, "time": "08:30", "type": "talk", "minutes": 15},  # 翌朝(少し寝坊)
        {"day": 1, "time": "20:00", "type": "talk", "minutes": 60},
        # 穏やかな会話
        {"day": 1, "time": "20:10", "type": "pulse", "hormone": "serotonin", "amount": 0.15},
    ],
}


def _parse_start(text: str | None) -> datetime:
    if text:
        return datetime.fromisoformat(text).astimezone()
    today = datetime.now().astimezone()
    return today.replace(hour=6, minute=0, second=0, microsecond=0)


def _event_time(start: datetime, ev: dict[str, Any]) -> datetime:
    """day 日目の HH:MM(start の日を 0 日目とする)。"""
    h, m = str(ev["time"]).split(":")
    day0 = start.replace(hour=0, minute=0, second=0, microsecond=0)
    return day0 + timedelta(days=int(ev.get("day", 0)), hours=int(h), minutes=int(m))


def _load_params(pack: Path | None) -> body.BodyParams:
    if pack is None:
        return body.params_from({})
    import yaml  # core の依存に入っている

    manifest = yaml.safe_load(pack.read_text(encoding="utf-8")) or {}
    return body.params_from(manifest.get("affect") or {})


def simulate(scenario: dict[str, Any], params: body.BodyParams) -> list[dict[str, Any]]:
    """筋書きを流し、step_minutes ごとの値の行を返す。"""
    start = _parse_start(scenario.get("start"))
    end = start + timedelta(hours=float(scenario.get("hours", 24)))
    step = timedelta(minutes=float(scenario.get("step_minutes", 10)))

    # 出来事を「時刻 → すること」の一覧にほどく(talk は1分ごとの会話に分ける)
    actions: list[tuple[datetime, str, dict[str, Any]]] = []
    for ev in scenario.get("events", []):
        at = _event_time(start, ev)
        if ev["type"] == "talk":
            for i in range(int(ev.get("minutes", 1))):
                actions.append((at + timedelta(minutes=i), "talk", ev))
        elif ev["type"] == "pulse":
            actions.append((at, "pulse", ev))
        else:
            raise ValueError(f"知らない出来事の種類です: {ev['type']!r}")
    actions.sort(key=lambda a: a[0])

    state = body.BodyState()
    rows: list[dict[str, Any]] = []
    t = start
    i = 0
    while t <= end:
        # この時刻までの出来事を、起きた順に当てる
        while i < len(actions) and actions[i][0] <= t:
            at, kind, ev = actions[i]
            if kind == "talk":
                state = body.touch(state, at, params)
            else:
                hormone, amount = str(ev["hormone"]), float(ev["amount"])
                state.pulses.append(body.make_pulse(hormone, amount, at, params, source="sim"))
            i += 1
        lv = body.levels(state, t, params)
        pad = body.body_pad(lv, params)
        row: dict[str, Any] = {"time": t.strftime("%m-%d %H:%M")}
        row.update({name: round(lv[name], 3) for name in body.HORMONES})
        row.update({"P": round(pad[0], 3), "A": round(pad[1], 3), "D": round(pad[2], 3)})
        rows.append(row)
        t += step
    return rows


def write_png(rows: list[dict[str, Any]], path: Path) -> None:
    try:
        import matplotlib

        matplotlib.use("Agg")  # 画面を出さずにファイルへ描く
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib が無いので PNG は作りません(pip install matplotlib)", file=sys.stderr)
        return
    xs = list(range(len(rows)))
    ticks = xs[:: max(1, len(xs) // 12)]
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 7), sharex=True)
    for name in body.HORMONES:
        ax1.plot(xs, [r[name] for r in rows], label=name)
    ax1.set_ylim(0, 1)
    ax1.set_ylabel("hormone level")
    ax1.legend(loc="upper right", fontsize=8, ncol=4)
    for key in ("P", "A", "D"):
        ax2.plot(xs, [r[key] for r in rows], label=key)
    ax2.axhline(0, color="gray", linewidth=0.5)
    ax2.set_ylim(-1, 1)
    ax2.set_ylabel("PAD (body only)")
    ax2.legend(loc="upper right", fontsize=8)
    ax2.set_xticks(ticks, [rows[k]["time"] for k in ticks], rotation=45, fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    print(f"グラフ: {path}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="疑似感情(体の層)のシミュレーター")
    ap.add_argument("--scenario", type=Path, help="筋書きの JSON。省くと組み込みの2日分")
    ap.add_argument("--pack", type=Path, help="性格に使う Pack の character.yaml(affect: 欄)")
    ap.add_argument("--out", type=Path, help="CSV の出力先。省くと画面に出す")
    ap.add_argument("--png", type=Path, help="グラフの出力先(matplotlib が必要)")
    args = ap.parse_args(argv)

    scenario = json.loads(args.scenario.read_text(encoding="utf-8")) if args.scenario else BUILTIN
    rows = simulate(scenario, _load_params(args.pack))
    if args.out:
        # Excel で開いても文字化けしないよう、BOM 付きの UTF-8 で書く
        with args.out.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"表: {args.out}({len(rows)} 行)", file=sys.stderr)
    else:
        w = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    if args.png:
        write_png(rows, args.png)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
