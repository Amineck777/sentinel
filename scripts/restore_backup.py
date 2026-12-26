"""バックアップの ZIP から、記憶・人格・設定をまとめて戻す(ADR 0131)。

新しい PC に移すとき、壊れてアプリが開けないときに使う。
記憶だけを前の日に戻すなら、歯車 → エヴァの行動 → バックアップ の「この日に戻す」の方が簡単。

使い方(リポジトリ直下から。先にアプリを閉じる):
  core\\.venv\\Scripts\\python.exe scripts\\restore_backup.py "D:\\エヴァのバックアップ\\eva-….zip"

PC の外に置いた暗号化コピー(….evabackup)も、そのまま渡せる。合言葉を聞かれる。

  --memory-only   記憶の本体だけを戻す(人格と設定はそのまま)
  --yes           確認の質問をしない

今あるファイルは消さず、{データの場所}\\before-restore-日時\\ へよけてから置く。
一緒に守っていたフォルダ(persona_private など)は、元の場所が空いていればそこへ、
もうあれば隣に「名前.restored-日時」で置く(手元で直した分を上書きしないため)。
"""

from __future__ import annotations

import argparse
import getpass
import os
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import psutil
from sentinel_core.backup import archive, restore, vault
from sentinel_core.backup.archive import BackupError
from sentinel_core.settings import Settings, shell_settings_path


def core_is_running() -> bool:
    """コアが動いているか。動いたまま入れ替えると、開いている記憶が壊れる。"""
    for p in psutil.process_iter(["name", "cmdline"]):
        name = (p.info["name"] or "").lower()
        args = p.info["cmdline"] or []
        if name.startswith("sentinel-core") or "sentinel_core" in args:
            return True
    return False


def set_aside(path: Path, aside: Path) -> None:
    """今あるファイル・フォルダを、よけておく場所へ移す。"""
    if path.exists():
        aside.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(aside / path.name))


def restore_files(src: Path, manifest: dict, data_dir: Path, stamp: str) -> None:
    """記憶の本体のほか(人格・設定・学習データ・一緒に守っていたフォルダ)を戻す。"""
    aside = data_dir / f"before-restore-{stamp}"
    names = list(manifest["files"])

    if "data/config.yaml" in names:
        set_aside(data_dir / "config.yaml", aside)
        archive.extract(src, "data/config.yaml", data_dir / "config.yaml")
    if any(n.startswith("data/characters/") for n in names):
        set_aside(data_dir / "characters", aside)
    for n in names:
        if n.startswith("data/characters/"):
            archive.extract(src, n, data_dir / n.removeprefix("data/"))
        elif n.startswith("training/") and not (data_dir / n).exists():
            # 学習データは日時つきの名前なので、同じ名前があれば同じ中身
            archive.extract(src, n, data_dir / n)
    if "shell/shell-settings.json" in names:
        shell = shell_settings_path()
        if os.environ.get("SENTINEL_DATA_DIR"):
            # 別の場所で戻す練習をしているとき。本物の画面の設定は変えない
            shell = data_dir / "shell-settings.json"
        set_aside(shell, aside)
        archive.extract(src, "shell/shell-settings.json", shell)

    for entry in manifest.get("extra", []):
        home = Path(entry["path"])
        dest = home.with_name(f"{home.name}.restored-{stamp}") if home.exists() else home
        for n in names:
            if n.startswith(entry["key"] + "/"):
                archive.extract(src, n, dest / n.removeprefix(entry["key"] + "/"))
        print(f"フォルダを置きました: {dest}")
    if aside.exists():
        print(f"前からあったファイルはここへよけました: {aside}")


def open_vault(path: Path, folder: Path) -> Path:
    """暗号化コピーを、合言葉で開いて folder に ZIP として置く。"""
    passphrase = getpass.getpass("合言葉(打っても画面には出ません): ")
    dest = folder / f"{path.stem}.zip"
    print("開いています…")
    vault.decrypt(path, dest, passphrase)
    return dest


def main() -> int:
    parser = argparse.ArgumentParser(description="バックアップの ZIP・暗号化コピーから戻す")
    parser.add_argument("zip", type=Path)
    parser.add_argument("--memory-only", action="store_true", help="記憶の本体だけを戻す")
    parser.add_argument("--yes", action="store_true", help="確認の質問をしない")
    args = parser.parse_args()

    if core_is_running():
        print("アプリ(コア)が動いています。閉じてから、もう一度実行してください。")
        return 1
    if args.zip.suffix == vault.SUFFIX:
        # 開いた ZIP は暗号化されていないので、終わったら(失敗しても)フォルダごと消す
        with tempfile.TemporaryDirectory(prefix="eva-restore-") as tmp:
            try:
                args.zip = open_vault(args.zip, Path(tmp))
            except (BackupError, OSError) as e:
                print(e)
                return 1
            return run(args)
    return run(args)


def run(args: argparse.Namespace) -> int:
    """ZIP から戻す。"""
    settings = Settings.load()
    try:
        manifest = archive.read_manifest(args.zip)
        archive.verify(args.zip, manifest)
    except BackupError as e:
        print(e)
        return 1
    counts = manifest["counts"]
    print(f"バックアップ: {args.zip.name}({manifest['at']} に取ったもの)")
    print(f"会話 {counts['messages']} 件・事実 {counts['facts']} 件・出来事 {counts['episodes']} 件")
    print(f"戻す先: {settings.data_dir}")
    what = "記憶" if args.memory_only else "記憶・人格・設定"
    if not args.yes and input(f"{what}をこの時点に戻しますか?(y/N) ").strip().lower() != "y":
        print("やめました。")
        return 1

    try:
        restore.schedule(settings.data_dir, args.zip.resolve())
    except BackupError as e:
        print(e)
        return 1
    if not restore.apply_pending(settings.data_dir, settings.db_path):
        print("記憶を戻せませんでした。元の記憶はそのままです(理由は上のエラー)。")
        return 1
    print("記憶を戻しました。")
    if not args.memory_only:
        try:
            stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
            restore_files(args.zip.resolve(), manifest, settings.data_dir, stamp)
        except OSError as e:
            print(f"記憶は戻しましたが、ほかのファイルの途中で止まりました: {e}")
            return 1
        print("次に: Ollama で eva を作り直し、検索の API キーを歯車で入れ直してください。")
        print("手順は MAINTENANCE.md「記憶のバックアップ」にあります。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
