"""人格の評価セットを回す(人格のぶれを測る。設計案 v0.1 / 学習ノート・手入れ帳「評価セット」)。

使い方(リポジトリ直下で。Windows は1行ずつ):

    core\\.venv\\Scripts\\python.exe scripts\\eval_persona.py check --pack <Packフォルダ>
    core\\.venv\\Scripts\\python.exe scripts\\eval_persona.py check --pack <Packフォルダ> --train <学習データ.jsonl>
    core\\.venv\\Scripts\\python.exe scripts\\eval_persona.py run --pack <Packフォルダ>
    core\\.venv\\Scripts\\python.exe scripts\\eval_persona.py run --pack <Packフォルダ> --set motion.ask_llm_for_tags=true
    core\\.venv\\Scripts\\python.exe scripts\\eval_persona.py run --pack <Packフォルダ> --mode raw --model gemma4:e4b
    core\\.venv\\Scripts\\python.exe scripts\\eval_persona.py run --pack <Packフォルダ> --judge
    core\\.venv\\Scripts\\python.exe scripts\\eval_persona.py report <結果.json>
    core\\.venv\\Scripts\\python.exe scripts\\eval_persona.py compare <前回.json> <今回.json>
    core\\.venv\\Scripts\\python.exe scripts\\eval_persona.py set-key

- check : ケースの書き間違いを調べ、軸・分割ごとの数を出す。--train を付けると、学習データと
          同じ発話を使っているケースを探す(覚えた答えを測ってしまうのを防ぐ)
- run   : ケースをモデルに投げて採点する。結果は Pack の evals/runs/ に JSON と Markdown で残す
          (私的な Pack なら git に入らない)。送り方は --mode で選ぶ:
          core(既定): コアの本物の組み立て(人格 → 内面メモ → 記憶 …)を通す。ふだんの会話に近い。
                      ケースごとに空の一時フォルダでコアを組み立てるので、本物の記憶や気分は汚さない。
                      --set motion.ask_llm_for_tags=true のように設定を上書きして比べられる
          raw       : Ollama に人格の文と会話を直接送る。モデル同士の比べ合い向け(--model で替える)
          --judge を付けると、ケースの judge: の観点で LLM に 1〜5 点を付けさせる
          (参考値。合否には入れない)。審査役は設定 eval.judge.provider(既定 ollama = 手元)。
          --judge-provider anthropic で Claude にもできるが、エヴァの人格の文と会話を外部に送る
- report : 保存した JSON から Markdown を作り直す
- compare: 2回の結果を比べる。口調・呼び方・価値観(A〜C)が下がったら ⚠ を付ける。
           結果は今回の JSON の横に _compare.md として残す
- set-key: Claude で審査するときの API キーを、Windows の資格情報マネージャーに入れる
           (入力は画面に出ない)

<Packフォルダ> はパスか、入れてある Pack の id(例: eva)。エヴァはふだん
C:\\Myself_Project\\AI_Assistant\\persona_private\\sentinel_pack\\eva を指す(結果もそこに残る)。
split は既定で dev。test は「採用するか決めるとき」だけ回す(中身を見て合わせ込まないため)。
どちらのモードでも、ふだんの会話の履歴・記憶・疑似感情には何も残らない。
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import httpx

# リポジトリの core/ を読み込めるようにする(core\.venv から動かす前提だが、念のため)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from sentinel_core.agent.prompts import PROMPT_VERSION, build_system, persona_hash  # noqa: E402
from sentinel_core.character.pack import load_pack  # noqa: E402
from sentinel_core.evals.cases import AXES, CaseError, load_cases, overlap_with_training  # noqa: E402
from sentinel_core.evals.compare import render_compare
from sentinel_core.evals.core_mode import check_state, core_factory, parse_set
from sentinel_core.evals.judge import (
    ANTHROPIC_KEY_NAME,
    JudgeFn,
    anthropic_judge,
    ollama_judge,
)
from sentinel_core.evals.report import render  # noqa: E402
from sentinel_core.evals.rules import load_rules  # noqa: E402
from sentinel_core.evals.runner import (
    ConversationFactory,
    OllamaRawChat,
    raw_factory,
    run_cases,
)  # noqa: E402
from sentinel_core.memory.embedder import ollama_base
from sentinel_core.secret_store import SecretStoreError, set_secret  # noqa: E402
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
        for case in cases:
            check_state(case)  # 気分の固定(core モードで使う)の書き間違いも見る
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
            print(
                f"\n学習データと同じ発話が {len(hits)} 個あります(言い回しを変えてください):"
            )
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
    if args.axis:
        # 軸で絞る(例: --axis F で道具の選び方だけ。--axis A,B で口調と呼び方)
        axes = {a.strip().upper() for a in args.axis.split(",")}
        cases = [c for c in cases if c.axis in axes]
    elif args.mode == "raw":
        # 軸 F(道具の選び方)は core モードでしか測れないので、raw では黙って外す
        cases = [c for c in cases if c.axis != "F"]
    if not cases:
        print("流すケースがありません(--split / --ids / --axis を確かめてください)")
        return 1
    if args.split in ("test", "all"):
        print(
            "※ test を流します。結果を見て人格の文を test に合わせ込まないでください\n"
        )

    settings = Settings.load()
    # コアと同じ決め方で人格の文を作る(file モードなら persona/system.md そのもの)
    system = build_system(pack, pack.system_fragment)
    meta = {
        "mode": args.mode,
        "pack": pack.id,
        "persona_hash": persona_hash(system),
        "prompt_version": PROMPT_VERSION,
        "split": args.split,
        "label": args.label or "",
        "started": datetime.now().isoformat(timespec="seconds"),
    }
    raw_chat: OllamaRawChat | None = None
    make: ConversationFactory
    if args.mode == "raw":
        model = args.model or pack.model or settings.chat_model
        raw_chat = OllamaRawChat(args.host or ollama_base(settings.llm_endpoint), model)
        make = raw_factory(raw_chat, system)
        if any(c.state for c in cases):
            print("※ raw モードでは、ケースの state:(気分の固定)は使いません\n")
    else:
        if args.host:
            print(
                "core モードでは --host は使えません(--set llm.endpoint=... で上書きしてください)"
            )
            return 1
        try:
            overrides = parse_set(args.set or [])
            for case in cases:
                check_state(case)
        except ValueError as e:
            print(f"書き間違いがあります: {e}")
            return 1
        # モデルは Pack の llm.model が優先(コアと同じ決め方)。無ければ設定の llm.chat_model
        # --model を付けたときは、Pack の写しの llm.model を書き換えてそのモデルで流す
        # (ベースモデルの比較: 人格の文・設定はそのままで、土台のモデルだけ替える)
        chat_model = overrides.get("llm", {}).get("chat_model", settings.chat_model)
        model = args.model or pack.model or str(chat_model)
        meta["overrides"] = overrides
        make = core_factory(settings.data, pack_dir, pack.id, overrides, model=args.model)
    meta["model"] = model
    judge: JudgeFn | None = None
    if args.judge:
        cfg = settings.data["eval"]["judge"]
        provider = args.judge_provider or str(cfg["provider"])
        timeout = float(cfg["timeout_sec"])
        if provider == "anthropic":
            print(
                "※ 審査に Claude を使います。エヴァの人格の文と会話を外部(Anthropic)に送ります\n"
            )
            try:
                judge = anthropic_judge(
                    str(cfg["anthropic_model"]),
                    str(cfg["anthropic_effort"]),
                    timeout=timeout,
                )
            except RuntimeError as e:
                print(e)
                return 1
        else:
            base = args.host or ollama_base(settings.llm_endpoint)
            judge = ollama_judge(base, str(cfg["ollama_model"]), timeout=timeout)
        meta["judge"] = provider

    def progress(n: int, total: int, case: object) -> None:
        print(f"\r{n}/{total} を流しています…", end="", flush=True)

    try:
        result = run_cases(
            cases,
            make=make,
            rules=rules,
            repeat=args.repeat,
            meta=meta,
            progress=progress,
            judge=judge,
            persona=system,
        )
    except (OSError, httpx.HTTPError) as e:
        print(f"\nOllama に接続できません: {e}")
        return 1
    finally:
        if raw_chat:
            raw_chat.close()
    print()
    data = result.to_dict()
    report = render(data)
    out = Path(args.out) if args.out else pack_dir / "evals" / "runs"
    out.mkdir(parents=True, exist_ok=True)
    stem = datetime.now().strftime("%Y%m%d-%H%M") + (
        f"_{args.label}" if args.label else ""
    )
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


def cmd_compare(args: argparse.Namespace) -> int:
    old = json.loads(Path(args.before).read_text(encoding="utf-8"))
    new_path = Path(args.after)
    new = json.loads(new_path.read_text(encoding="utf-8"))
    text = render_compare(old, new)
    # 今回の結果の横に残す(あとで「何と比べてどうだったか」を読み返せるように)
    out = new_path.with_name(new_path.stem + "_compare.md")
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"保存しました: {out}")
    return 0


def cmd_set_key(args: argparse.Namespace) -> int:
    # 入力は画面に出さない(getpass)。空のまま Enter で、入っているキーを消す
    key = getpass.getpass("Claude の API キー(空で Enter なら消す): ").strip()
    try:
        set_secret(ANTHROPIC_KEY_NAME, key or None)
    except SecretStoreError as e:
        print(e)
        return 1
    print("入れました" if key else "消しました")
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows の端末でも日本語を出す
    ap = argparse.ArgumentParser(description="人格の評価セットを回す")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser(
        "check", help="ケースの書き間違いと、学習データとの重なりを調べる"
    )
    p.add_argument("--pack", required=True, help="Pack のフォルダか id")
    p.add_argument(
        "--train", help="学習データ(main_persona.jsonl など)。重なりを調べる"
    )
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("run", help="ケースをモデルに投げて採点する")
    p.add_argument("--pack", required=True, help="Pack のフォルダか id")
    p.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    p.add_argument(
        "--mode", default="core", choices=["core", "raw"], help="送り方(既定 core)"
    )
    p.add_argument(
        "--set",
        action="append",
        help="core モードで設定を上書きする(例: motion.ask_llm_for_tags=true)。何度でも書ける",
    )
    p.add_argument(
        "--model",
        help="使うモデル(例: eva-26b)。既定は Pack の llm.model。core モードでも人格の文はそのまま",
    )
    p.add_argument(
        "--repeat", type=int, default=1, help="1ケースを何回流すか(ぶれを見る)"
    )
    p.add_argument("--ids", help="このケースだけ流す(カンマ区切り)")
    p.add_argument("--axis", help="この軸だけ流す(例: F、A,B)")
    p.add_argument("--label", help="結果のファイル名に付ける目印(例: before-tags)")
    p.add_argument(
        "--host", help="raw モードの Ollama の場所。既定は設定の llm.endpoint から"
    )
    p.add_argument("--out", help="結果を置くフォルダ。既定は Pack の evals/runs/")
    p.add_argument(
        "--judge", action="store_true", help="LLM 審査もする(参考値。時間が延びる)"
    )
    p.add_argument(
        "--judge-provider",
        choices=["ollama", "anthropic"],
        help="審査役。既定は設定の eval.judge.provider(ollama)",
    )
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("report", help="保存した結果(JSON)から Markdown を作り直す")
    p.add_argument("result")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("compare", help="2回の結果を比べる(前回 → 今回)")
    p.add_argument("before", help="前回の結果(JSON)")
    p.add_argument("after", help="今回の結果(JSON)")
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("set-key", help="Claude で審査するときの API キーを入れる")
    p.set_defaults(func=cmd_set_key)

    args = ap.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
