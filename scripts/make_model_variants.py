"""エヴァの Modelfile から、土台のモデルだけ替えた「別名」を作る(ベースモデルの比較。2026-12-12〜)。

ベースモデルを比べるとき、人格(SYSTEM)・お手本の会話(MESSAGE)・温度などの設定(PARAMETER)は
今の eva と同じにして、土台(FROM)だけを替えたい。手で Modelfile をコピーして直すと
どこかがずれるので、このスクリプトで今の Modelfile から機械的に作る。

使い方(リポジトリ直下で。Windows は1行ずつ):
    core\\.venv\\Scripts\\python.exe scripts\\make_model_variants.py
    core\\.venv\\Scripts\\python.exe scripts\\make_model_variants.py --dry-run
    core\\.venv\\Scripts\\python.exe scripts\\make_model_variants.py --variant eva-q4=qwen4:4b

- 既定では eva-26b(gemma4:26b)と eva-q9(qwen3.5:9b)の2つを作る
- Modelfile の場所の既定は ..\\persona_private\\ollama\\Modelfile(リポジトリの1つ上の私的フォルダ)
- 作った Modelfile は元の隣に `Modelfile.<別名>` で残す(何で作ったか後から見られるように)
- 元の Modelfile と、今の eva には触らない
- 土台のモデルが入っていなければ `ollama pull` を先に案内して、その別名は飛ばす
- TEMPLATE 行(会話の書式)があれば外す。書式は土台ごとに違うので、土台のものを使わせるため
  (今のエヴァの Modelfile には TEMPLATE は無い)
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
# 今のエヴァの Modelfile の置き場所(私的フォルダ。git には入れない)
DEFAULT_MODELFILE = REPO.parent / "persona_private" / "ollama" / "Modelfile"
# 既定で作る別名 = 土台のモデル(設計 v0.1 で比べると決めた2つ)
DEFAULT_VARIANTS = ("eva-26b=gemma4:26b", "eva-q9=qwen3.5:9b")

# FROM の行(1行)。行頭から、大文字小文字は問わない(Modelfile の命令は大文字小文字を区別しない)
_FROM_LINE = re.compile(r"^FROM[ \t]+.*$", re.MULTILINE | re.IGNORECASE)
# TEMPLATE の塊。""" で囲んだ複数行か、1行のどちらか
_TEMPLATE_BLOCK = re.compile(
    r'^TEMPLATE[ \t]+(?:""".*?"""|[^\n]*)\n?', re.MULTILINE | re.IGNORECASE | re.DOTALL
)


def parse_variant(text: str) -> tuple[str, str]:
    """「eva-26b=gemma4:26b」を (別名, 土台) にする。"""
    name, sep, base = text.partition("=")
    name, base = name.strip(), base.strip()
    if not sep or not name or not base:
        raise ValueError(f"--variant は「別名=土台のモデル」の形で書いてください: {text!r}")
    return name, base


def render(modelfile_text: str, base_model: str) -> str:
    """Modelfile の FROM を base_model に替え、TEMPLATE を外した文字列を返す。

    SYSTEM・MESSAGE・PARAMETER はそのまま残す(比べるときに違うのは土台だけにするため)。
    """
    if not _FROM_LINE.search(modelfile_text):
        raise ValueError("Modelfile に FROM の行がありません")
    if re.search(r"^ADAPTER[ \t]", modelfile_text, re.MULTILINE | re.IGNORECASE):
        # LoRA は土台ごとに作り直しが要る。別の土台に同じ LoRA を貼ると壊れた返事になる
        raise ValueError(
            "Modelfile に ADAPTER(LoRA)があります。LoRA は土台のモデルごとに作り直しが要るので、"
            "別の土台へはそのまま写せません"
        )
    out = _FROM_LINE.sub(lambda _m: f"FROM {base_model}", modelfile_text, count=1)
    return _TEMPLATE_BLOCK.sub("", out)


def installed_models() -> set[str] | None:
    """`ollama list` に出るモデル名の集まり。ollama が見つからなければ None。"""
    try:
        res = subprocess.run(
            ["ollama", "list"], capture_output=True, text=True, encoding="utf-8", check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    names: set[str] = set()
    for line in res.stdout.splitlines()[1:]:  # 1行目は見出し
        if line.strip():
            name = line.split()[0]
            names.add(name)
            # 「gemma4:latest」は「gemma4」とも書けるので、両方を入れておく
            if name.endswith(":latest"):
                names.add(name[: -len(":latest")])
    return names


def main() -> int:
    ap = argparse.ArgumentParser(description="土台のモデルだけ替えたエヴァの別名を作る")
    ap.add_argument("--modelfile", type=Path, default=DEFAULT_MODELFILE, help="今の Modelfile")
    ap.add_argument(
        "--variant",
        action="append",
        help="「別名=土台のモデル」。何度でも書ける。省略時は eva-26b と eva-q9",
    )
    ap.add_argument(
        "--dry-run", action="store_true", help="Modelfile を作るだけで ollama create しない"
    )
    args = ap.parse_args()

    # Windows のコンソールでも日本語が崩れないように UTF-8 で出す
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    if not args.modelfile.is_file():
        print(f"Modelfile が見つかりません: {args.modelfile}(--modelfile で場所を指定してください)")
        return 1
    try:
        variants = [parse_variant(v) for v in (args.variant or DEFAULT_VARIANTS)]
    except ValueError as e:
        print(e)
        return 1
    text = args.modelfile.read_text(encoding="utf-8")
    have = None if args.dry_run else installed_models()
    if not args.dry_run and have is None:
        print("ollama が見つかりません。Ollama を起動してから、もう一度実行してください")
        return 1

    failed = False
    for name, base in variants:
        try:
            body = render(text, base)
        except ValueError as e:
            print(f"× {name}: {e}")
            return 1
        out = args.modelfile.with_name(f"Modelfile.{name}")
        out.write_text(body, encoding="utf-8")
        if args.dry_run:
            print(f"・{name}: {out} を作りました(ollama create はしていません)")
            continue
        if have is not None and base not in have:
            print(
                f"× {name}: 土台の {base} が入っていません。"
                f"先に `ollama pull {base}` を実行してください"
            )
            failed = True
            continue
        print(f"… {name} を作っています(FROM {base})")
        res = subprocess.run(["ollama", "create", name, "-f", str(out)])
        if res.returncode != 0:
            print(f"× {name}: ollama create が失敗しました")
            failed = True
            continue
        print(f"○ {name} を作りました")
    if shutil.which("ollama") and not args.dry_run:
        print("\n確認: `ollama list` に別名が並んでいれば準備完了です")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
