"""人格の評価セットを回す(人格のぶれを測る。設計案 v0.1 / 学習ノート・手入れ帳「評価セット」)。

使い方(リポジトリ直下で。Windows は1行ずつ):

    core\\.venv\\Scripts\\python.exe scripts\\eval_persona.py check --pack <Packフォルダ>
    core\\.venv\\Scripts\\python.exe scripts\\eval_persona.py check --pack <Packフォルダ> --train <学習データ.jsonl>
    core\\.venv\\Scripts\\python.exe scripts\\eval_persona.py run --pack <Packフォルダ>
    core\\.venv\\Scripts\\python.exe scripts\\eval_persona.py run --pack <Packフォルダ> --model gemma4:e4b --repeat 3
    core\\.venv\\Scripts\\python.exe scripts\\eval_persona.py report <結果.json>

- check : ケースの書き間違いを調べ、軸・分割ごとの数を出す。--train を付けると、学習データと
          同じ発話を使っているケースを探す(覚えた答えを測ってしまうのを防ぐ)
- run   : ケースをモデルに投げて採点する。今は raw モード(Ollama に人格の文と会話を直接送る)。
          結果は Pack の evals/runs/ に JSON と Markdown で残す(私的な Pack なら git に入らない)
- report: 保存した JSON から Markdown を作り直す

<Packフォルダ> はパスか、入れてある Pack の id(例: eva)。エヴァはふだん
C:\\Myself_Project\\AI_Assistant\\persona_private\\sentinel_pack\\eva を指す(結果もそこに残る)。
split は既定で dev。test は「採用するか決めるとき」だけ回す(中身を見て合わせ込まないため)。
会話の履歴・記憶・疑似感情には何も残らない(コアを通さないため)。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

# リポジトリの core/ を読み込めるようにする(core\.venv から動かす前提だが、念のため)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from sentinel_core.agent.prompts import PROMPT_VERSION, build_system, persona_hash  # noqa: E402
from sentinel_core.character.pack import load_pack  # noqa: E402
from sentinel_core.evals.cases import AXES, CaseError, load_cases, overlap_with_training  # noqa: E402
from sentinel_core.evals.report import render  # noqa: E402
from sentinel_core.evals.rules import load_rules  # noqa: E402
from sentinel_core.evals.runner import OllamaRawChat, run_cases  # noqa: E402
from sentinel_core.memory.embedder import ollama_base  # noqa: E402
from sentinel_core.settings import Settings  # noqa: E402


def resolve_pack(arg: str) -> Path:
    """パスならそのまま、そうでなければ入れてある Pack(characters/<id>)を指す。"""
    path = Path(arg).expanduser()
    if (path / "character.yaml").is_file():
        return path.resolve()
    installed = Settings.load().characters_dir / arg
    if (installed / "character.yaml").is_file():
        return installed
    raise SystemExit(f"Pack が見つかりません(character.yaml が無い): {arg}")


def cmd_check(args: argparse.Namespace) -> int:
    pack_dir = resolve_pack(args.pack)
    try:
        cases = load_cases(pack_dir / "evals" / "cases")
        rules = load_rules(pack_dir)
    except (CaseError, ValueError) as e:
        print(f"書き間違いがあります: {e}")
        return 1
    count = Counter((c.axis, c.split) for c in cases)
    print(f"ケース {len(cases)} 個(問題なし)\n")
    print("| 軸 | dev | test |\n| --- | ---: | ---: |")
    for axis, name in AXES.items():
        print(f"| {axis} {name} | {count[(axis, 'dev')]} | {count[(axis, 'test')]} |")
    print(
        f"\n口調ルール: 一人称 {rules.first_person} / 呼び方 {rules.call_name}"
        f"(1返事 {rules.call_name_max} 回まで) / {rules.max_chars} 字まで"
        f" / 禁止 {len(rules.forbidden)} 個 / 敬語 {rules.politeness}"
    )
    if args.train:
        hits = overlap_with_training(cases, Path(args.train))
        if hits:
            print(f"\n学習データと同じ発話が {len(hits)} 個あります(言い回しを変えてください):")
            for cid, text in hits:
                print(f"- {cid}: {text}")
            return 1
        print("\n学習データと同じ発話はありません")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    pack_dir = resolve_pack(args.pack)
    pack = load_pack(pack_dir)
    if not pack.valid:
        print(f"Pack が不正です: {pack.error}")
        return 1
    try:
        cases = load_cases(pack_dir / "evals" / "cases")
        rules = load_rules(pack_dir)
    except (CaseError, ValueError) as e:
        print(f"書き間違いがあります: {e}")
        return 1
    if args.split != "all":
        cases = [c for c in cases if c.split == args.split]
    if args.ids:
        wanted = set(args.ids.split(","))
        cases = [c for c in cases if c.id in wanted]
    if not cases:
        print("流すケースがありません(--split / --ids を確かめてください)")
        return 1
    if args.split in ("test", "all"):
        print("※ test を流します。結果を見て人格の文を test に合わせ込まないでください\n")

    settings = Settings.load()
    model = args.model or pack.model or settings.chat_model
    # コアと同じ決め方で人格の文を作る(file モードなら persona/system.md そのもの)
    system = build_system(pack, pack.system_fragment)
    chat = OllamaRawChat(args.host or ollama_base(settings.llm_endpoint), model)
    meta = {
        "mode": "raw",
        "model": model,
        "pack": pack.id,
        "persona_hash": persona_hash(system),
        "prompt_version": PROMPT_VERSION,
        "split": args.split,
        "label": args.label or "",
        "started": datetime.now().isoformat(timespec="seconds"),
    }

    def progress(n: int, total: int, case: object) -> None:
        print(f"\r{n}/{total} を流しています…", end="", flush=True)

    try:
        result = run_cases(
            cases,
            chat=chat,
            rules=rules,
            system=system,
            repeat=args.repeat,
            meta=meta,
            progress=progress,
        )
    except OSError as e:
        print(f"\nOllama に接続できません: {e}")
        return 1
    finally:
        chat.close()
    print()
    data = result.to_dict()
    report = render(data)
    out = Path(args.out) if args.out else pack_dir / "evals" / "runs"
    out.mkdir(parents=True, exist_ok=True)
    stem = datetime.now().strftime("%Y%m%d-%H%M") + (f"_{args.label}" if args.label else "")
    (out / f"{stem}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    (out / f"{stem}.md").write_text(report, encoding="utf-8")
    print(report)
    print(f"保存しました: {out / stem}.json / .md")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    data = json.loads(Path(args.result).read_text(encoding="utf-8"))
    print(render(data))
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows の端末でも日本語を出す
    ap = argparse.ArgumentParser(description="人格の評価セットを回す")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("check", help="ケースの書き間違いと、学習データとの重なりを調べる")
    p.add_argument("--pack", required=True, help="Pack のフォルダか id")
    p.add_argument("--train", help="学習データ(main_persona.jsonl など)。重なりを調べる")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("run", help="ケースをモデルに投げて採点する(raw モード)")
    p.add_argument("--pack", required=True, help="Pack のフォルダか id")
    p.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    p.add_argument("--model", help="使うモデル。既定は Pack の llm.model か設定の llm.chat_model")
    p.add_argument("--repeat", type=int, default=1, help="1ケースを何回流すか(ぶれを見る)")
    p.add_argument("--ids", help="このケースだけ流す(カンマ区切り)")
    p.add_argument("--label", help="結果のファイル名に付ける目印(例: before-tags)")
    p.add_argument("--host", help="Ollama の場所。既定は設定の llm.endpoint から")
    p.add_argument("--out", help="結果を置くフォルダ。既定は Pack の evals/runs/")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("report", help="保存した結果(JSON)から Markdown を作り直す")
    p.add_argument("result")
    p.set_defaults(func=cmd_report)

    args = ap.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
