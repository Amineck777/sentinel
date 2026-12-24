"""記憶の健康診断: 実際の記憶の様子を数える(記憶まわりの調整 設計書 v0.1 の段1)。

調整値を「見直す目安」どおりに直してよいかは、実際の記憶を数えないと分からない。
LLM は使わず、数秒で終わる。

使い方(リポジトリ直下で。Windows は1行ずつ):
    core\\.venv\\Scripts\\python.exe scripts\\memory_report.py
    core\\.venv\\Scripts\\python.exe scripts\\memory_report.py --details

- 画面に出すのは数字だけ。記憶の文は出さないので、そのまま貼って見せられる
- --details を付けると、混ざりものの疑いがある記憶の文を手元のファイルにだけ書き出す
  (置き場所は {APP_DATA}\\memory_check\\。git の外)
- 記憶は書き換えない。DB を一時フォルダへ写し、写しの方を数える(アプリは起動したままでよい)
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import statistics
import sys
import tempfile
from collections import Counter
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Any

# リポジトリの core/ を読み込めるようにする(core\.venv から動かす前提だが、念のため)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from sentinel_core.db import Store, copy_db  # noqa: E402
from sentinel_core.memory.graph import ENTITY_KINDS  # noqa: E402
from sentinel_core.memory.longterm import LongTermStore  # noqa: E402
from sentinel_core.memory.recall import fixed_cost, wants_fixed  # noqa: E402
from sentinel_core.settings import Settings  # noqa: E402

STATUS = {
    "active": "使っている",
    "archived": "しまった",
    "superseded": "古い版",
    "forgotten": "忘れた",
}
ORIGIN = {
    "stated": "本人が言った",
    "extracted": "会話から",
    "inferred": "推測",
    "confirmed": "確かめた",
}
KIND = {
    "fact": "事実",
    "episode": "出来事",
    "person": "人物",
    "org": "組織",
    "place": "場所",
    "concept": "概念",
    "goal": "目標",
}
SLOT = {"fixed": "固定枠", "search": "検索", "related": "関係から"}
PROPOSAL = {"merge": "重複", "conflict": "食い違い", "weak_edge": "弱い推測"}
PROPOSAL_STATUS = {
    "pending": "未決",
    "held": "保留",
    "approved": "承認",
    "rejected": "却下",
    "clear": "問題なし",
}

# 「今〜している」のような、その時だけの事実の疑い。長く残す事実には普通は出てこない言葉
NOW_RE = re.compile(r"今日|昨日|明日|さっき|いま|今は|今、|現在|最中|ところ(だ|です|。|$)")
STATE_RE = re.compile(r"疲れ|疲労|眠い|眠気|空腹|お腹が(空|す)|だるい|頭が痛")
# 人・ものとして覚えても役に立たない、一般的な言葉
# fmt: off
COMMON_WORDS = frozenset({
    "仕事", "ご飯", "ごはん", "夕食", "朝食", "昼食", "食事", "会社", "学校", "家",
    "自宅", "部屋", "休日", "休み", "週末", "朝", "昼", "夜", "今日", "明日",
    "昨日", "天気", "雨", "睡眠", "健康", "体調", "趣味", "勉強", "会議", "予定",
    "時間", "お金", "買い物", "料理", "散歩", "運動", "映画", "音楽", "ゲーム", "本",
    "スマホ", "パソコン", "PC", "アプリ", "友達", "友人", "家族", "マスター",
})
# fmt: on
PAIR_LIMIT = 500  # 重複の候補を数える上限(これ以上は「500以上」とだけ言う)


def count_table(rows: list[tuple[str, str, int]], names: dict[str, str]) -> list[str]:
    """(行の名前, 列のキー, 件数) を Markdown の表にする。列は names の順で、合計を足す。"""
    cells = Counter({(r, c): n for r, c, n in rows})
    order = list(dict.fromkeys(r for r, _, _ in rows))
    # 知らない値(新しい版で増えた状態など)も、黙って落とさず列にする
    cols = [*names, *sorted({c for _, c, _ in rows} - names.keys())]
    out = [
        "| | " + " | ".join(names.get(c, c) for c in cols) + " | 合計 |",
        "|---|" + "---:|" * (len(cols) + 1),
    ]
    for r in order:
        values = [cells[(r, c)] for c in cols]
        out.append(f"| {r} | " + " | ".join(map(str, values)) + f" | {sum(values)} |")
    return out


def percent(part: int, whole: int) -> str:
    return f"{part * 100 / whole:.0f}%" if whole else "-"


def _groups(c: sqlite3.Connection, sql: str, names: dict[str, str]) -> list[tuple[str, str, int]]:
    """(種類, 列, 件数) を返す SQL を実行し、種類を日本語にして、names の順に並べる。"""
    order = list(names)
    rows = sorted(c.execute(sql), key=lambda r: order.index(r[0]) if r[0] in names else len(order))
    return [(names.get(r[0], str(r[0])), str(r[1]), int(r[2])) for r in rows]


def _seconds(values: list[float]) -> str:
    if not values:
        return "記録なし"
    return f"中央値 {statistics.median(values):.0f} 秒・最長 {max(values):.0f} 秒({len(values)}回)"


def _counts(c: sqlite3.Connection) -> list[str]:
    """件数: 種類ごとに、状態と確かさ。"""
    lines = ["## 件数", ""]
    by_status = "SELECT kind, status, COUNT(*) FROM mem_nodes GROUP BY kind, status"
    by_origin = (
        "SELECT kind, origin, COUNT(*) FROM mem_nodes WHERE status='active' GROUP BY kind, origin"
    )
    lines += [*count_table(_groups(c, by_status, KIND), STATUS), ""]
    lines += ["使っている記憶の確かさ:", ""]
    lines += [*count_table(_groups(c, by_origin, KIND), ORIGIN), ""]
    edges = c.execute(
        "SELECT COUNT(*) FROM mem_edges WHERE status='active' AND type<>'supersedes'"
    ).fetchone()[0]
    return [*lines, f"- つながりの線(版の置き換えを除く): {edges} 本"]


def _fixed(lt: LongTermStore, limit_tokens: int, today: date) -> list[str]:
    """固定枠: 入れたい事実を全部入れると何トークンか。"""
    facts = [f for f in lt.active_facts(limit=100_000) if wants_fixed(f, today)]
    costs = [fixed_cost(f) for f in facts]
    fits = used = 0
    for cost in costs:  # 思い出すときと同じく、上から入れて最初にあふれたところで止める
        if used + cost > limit_tokens:
            break
        used += cost
        fits += 1
    return [
        "## 固定枠(毎回入れる大事な事実)",
        "",
        f"- 入れたい事実: {len(facts)} 件・{sum(costs)} トークン(上限 {limit_tokens})",
        f"- 入りきらない事実: {len(facts) - fits} 件",
        f"- うち画面で固定したもの: {sum(1 for f in facts if f['pinned'])} 件",
    ]


def _usage(c: sqlite3.Connection) -> list[str]:
    """使われ方: 参照履歴(recall_traces)から。"""
    # 手元の資料(知識)は記憶ではないので数えない
    memories = "FROM recall_traces WHERE slot<>'knowledge'"
    turns = c.execute(f"SELECT COUNT(DISTINCT turn_id) {memories}").fetchone()[0]
    lines = ["## 使われ方(参照履歴)", "", f"- 記憶を入れた返答: {turns} 回"]
    if not turns:
        return lines
    slots = dict(c.execute(f"SELECT slot, COUNT(*) {memories} GROUP BY slot").fetchall())
    total = sum(slots.values())
    shares = "・".join(
        f"{SLOT.get(k, k)} {percent(slots[k], total)}"
        for k in [*SLOT, *(slots.keys() - SLOT)]
        if k in slots
    )
    lines.append(f"- 1回に入れた記憶: 平均 {total / turns:.1f} 件({shares})")
    for kind in ("fact", "episode"):
        n, never = c.execute(
            "SELECT COUNT(*), SUM(NOT EXISTS (SELECT 1 FROM recall_traces t WHERE t.item_id=n.id)) "
            "FROM mem_nodes n WHERE n.status='active' AND n.kind=?",
            (kind,),
        ).fetchone()
        lines.append(
            f"- 一度も思い出していない{KIND[kind]}: {never or 0} / {n} 件({percent(never or 0, n)})"
        )
    return lines


def _decisions(c: sqlite3.Connection) -> list[str]:
    """当たり具合: 整理係の提案と関係の推測を、マスターがどう決めたか。"""
    lines = ["## 当たり具合", "", "整理係の提案:", ""]
    proposals = _groups(
        c, "SELECT kind, status, COUNT(*) FROM mem_proposals GROUP BY kind, status", PROPOSAL
    )
    lines += count_table(proposals, PROPOSAL_STATUS) if proposals else ["- まだありません"]
    # 推測の線は、確かめると origin が confirmed に、違うと言うと status が rejected になる
    relations = _groups(
        c,
        "SELECT type, CASE WHEN status='rejected' THEN 'rejected' ELSE origin END, COUNT(*) "
        "FROM mem_edges WHERE (origin='inferred' AND status IN ('active','rejected')) "
        "OR (origin='confirmed' AND status='active') GROUP BY 1, 2",
        {},
    )
    lines += ["", "関係の推測:", ""]
    names = {"inferred": "まだ決めていない", "confirmed": "合っている", "rejected": "違う"}
    return lines + (count_table(relations, names) if relations else ["- まだありません"])


def suspects(c: sqlite3.Connection) -> dict[str, list[str]]:
    """混ざりものの疑いがある、使っている記憶の文。"""
    kinds = ",".join(f"'{k}'" for k in ENTITY_KINDS)
    facts = [r[0] for r in c.execute("SELECT content FROM facts WHERE status='active'")]
    names = [
        r[0]
        for r in c.execute(
            f"SELECT label FROM mem_nodes WHERE status='active' AND kind IN ({kinds})"
        )
    ]
    return {
        "その時だけの事実": [f for f in facts if NOW_RE.search(f) or STATE_RE.search(f)],
        "一般的な言葉の人・もの": [n for n in names if n.strip() in COMMON_WORDS],
    }


def duplicate_pairs(
    c: sqlite3.Connection, lt: LongTermStore, model: str, max_distance: float
) -> list[tuple[str, str, float]]:
    """意味がとても近い事実の組 (文, 文, 距離)。マスターや整理係が決め終えた組は除く。"""
    done = {
        frozenset((r[0], r[1]))
        for r in c.execute(
            "SELECT a_id, b_id FROM mem_proposals WHERE status IN ('approved','rejected','clear')"
        )
    }
    text = dict(c.execute("SELECT id, content FROM facts").fetchall())
    pairs = lt.close_pairs(model, ["fact"], max_distance=max_distance, limit=PAIR_LIMIT)
    return [(text[a], text[b], d) for a, b, d in pairs if frozenset((a, b)) not in done]


def _weight(c: sqlite3.Connection, db_bytes: int) -> list[str]:
    """重さ: DB の大きさ、変更の記録、記憶づくりと整理1回の時間。"""
    revisions = c.execute("SELECT COUNT(*) FROM mem_revisions").fetchone()[0]
    traces = c.execute("SELECT COUNT(*) FROM recall_traces").fetchone()[0]
    jobs = [
        r[0] / 1000
        for r in c.execute(
            "SELECT duration_ms FROM memory_jobs WHERE status='done' AND duration_ms IS NOT NULL"
        )
    ]
    failed = c.execute("SELECT COUNT(*) FROM memory_jobs WHERE status='failed'").fetchone()[0]
    runs = [
        (datetime.fromisoformat(r[1]) - datetime.fromisoformat(r[0])).total_seconds()
        for r in c.execute(
            "SELECT started_at, finished_at FROM mem_organize_runs "
            "WHERE status='done' AND finished_at IS NOT NULL"
        )
    ]
    return [
        "## 重さ",
        "",
        f"- DB の大きさ: {db_bytes / 1024 / 1024:.1f} MB",
        f"- 変更の記録: {revisions} 件、参照履歴: {traces} 件",
        f"- 記憶づくり1回: {_seconds(jobs)}、失敗 {failed} 回",
        f"- 整理1回: {_seconds(runs)}",
    ]


def report(db: Path, cfg: dict[str, Any], today: date) -> tuple[str, str]:
    """(数字だけの報告, 記憶の文が入る詳細)。db は写し(版が古ければここで上げる)。"""
    size = db.stat().st_size
    store = Store(db)
    lt = LongTermStore(store.path)
    with closing(sqlite3.connect(db)) as c:
        found = suspects(c)
        pairs = duplicate_pairs(
            c, lt, str(cfg["embed_model"] or ""), float(cfg["organize_fact_max_distance"])
        )
        n_pairs = f"{len(pairs)}{' 以上' if len(pairs) >= PAIR_LIMIT else ''}"
        sections = [
            [f"# 記憶の健康診断({today.isoformat()})"],
            _counts(c),
            _fixed(lt, int(cfg["fixed_tokens"]), today),
            _usage(c),
            _decisions(c),
            [
                "## 混ざりものの疑い",
                "",
                *(f"- {name}: {len(texts)} 件" for name, texts in found.items()),
                f"- 重複かもしれない事実の組(距離 {cfg['organize_fact_max_distance']} 以下、"
                f"まだ決めていないもの): {n_pairs} 組",
            ],
            _weight(c, size),
        ]
    details = ["# 混ざりものの疑い(記憶の文が入っています。人に見せないでください)"]
    for name, texts in found.items():
        details += ["", f"## {name}", "", *(f"- {t}" for t in texts)]
    details += ["", "## 重複かもしれない事実の組", ""]
    details += [f"- {d:.3f}: 「{a}」/「{b}」" for a, b, d in pairs]
    return "\n\n".join("\n".join(s) for s in sections), "\n".join(details)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows の画面でも日本語を出す
    ap = argparse.ArgumentParser(description="記憶の健康診断(数字だけを出す)")
    ap.add_argument("--data-dir", type=Path, help="アプリのデータの場所(ふだんは不要)")
    ap.add_argument("--details", action="store_true", help="疑いのある記憶の文を手元に書き出す")
    args = ap.parse_args()

    settings = Settings.load(args.data_dir)
    if not settings.db_path.exists():
        print(f"記憶の DB が見つかりません: {settings.db_path}", file=sys.stderr)
        return 1
    # Windows は開いたままのファイルを消せないことがある。写しが残っても困らないよう無視する
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        copy = Path(tmp) / "copy.db"
        copy_db(settings.db_path, copy)
        text, details = report(copy, settings.data["memory"], date.today())
    print(text)
    if args.details:
        out = settings.data_dir / "memory_check"
        out.mkdir(parents=True, exist_ok=True)
        path = out / "suspects.md"
        path.write_text(details, encoding="utf-8")
        print(f"\n疑いのある記憶の文(手元だけ): {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
