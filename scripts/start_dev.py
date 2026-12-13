"""ワンクリック開発起動: 最新を取り込み、コアとデスクトップアプリをまとめて立ち上げる。

リポジトリ直下の start-dev.bat から呼ばれる(直接でも動く)。やること:
  1. git pull(--no-pull で飛ばす)
  2. 依存の定義が前回から変わっていれば pip install / npm install
  3. Ollama が止まっていれば ollama serve を裏で起動(--no-ollama で飛ばす)
     自分で起動した分だけ最後に止める
  4. コアを別ウィンドウで起動(scripts/dev.py と同じ。固定 8765 / dev-token)し、ポートが開くまで待つ
  5. この窓で npm run tauri dev。アプリを閉じたらコア(と自分で起動した Ollama)も止める

使い方:
    core\\.venv\\Scripts\\python.exe scripts\\start_dev.py            # 全部
    core\\.venv\\Scripts\\python.exe scripts\\start_dev.py --no-pull  # 手元の変更を試すとき
    core\\.venv\\Scripts\\python.exe scripts\\start_dev.py --browser  # ブラウザ版
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE_DIR = ROOT / "core"
APP_DIR = ROOT / "app"

CORE_PORT = 8765  # scripts/dev.py(sentinel_core --dev)の固定ポート
VITE_PORT = 5173
OLLAMA_PORT = 11434  # Ollama の既定。OLLAMA_HOST で変えていればそちら(ollama_port)
OLLAMA_WAIT_SECONDS = 30.0
CORE_WAIT_SECONDS = 60.0

# 依存の定義ファイルと、前回入れたときの指紋を置く場所。
# 指紋は .venv / node_modules の中に置く(どちらも .gitignore 済みで、消せば入れ直しになる)
PY_DEPS = [CORE_DIR / "pyproject.toml"]
PY_STAMP = CORE_DIR / ".venv" / ".sentinel-deps"
JS_DEPS = [APP_DIR / "package.json", APP_DIR / "package-lock.json"]
JS_STAMP = APP_DIR / "node_modules" / ".sentinel-deps"


def say(msg: str) -> None:
    print(f"[start-dev] {msg}", flush=True)


def fingerprint(files: list[Path]) -> str:
    """依存の定義ファイルの中身から指紋を作る。無いファイルは「無い」ことを指紋に含める。"""
    h = hashlib.sha256()
    for f in files:
        h.update(f.name.encode())
        h.update(f.read_bytes() if f.exists() else b"<missing>")
    return h.hexdigest()


def needs_install(files: list[Path], stamp: Path) -> bool:
    """指紋が無い(初回・入れ直した)か、前回と違えば入れ直しが要る。"""
    if not stamp.exists():
        return True
    return stamp.read_text(encoding="utf-8").strip() != fingerprint(files)


def write_stamp(files: list[Path], stamp: Path) -> None:
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text(fingerprint(files), encoding="utf-8")


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def ollama_port(env: dict[str, str] | None = None) -> int:
    """OLLAMA_HOST(例: 127.0.0.1:11500 / http://0.0.0.0:11434)にポートがあればそれ、無ければ既定。"""
    host = (env if env is not None else dict(os.environ)).get("OLLAMA_HOST", "").strip()
    tail = host.rstrip("/").rsplit(":", 1)
    if len(tail) == 2 and tail[1].isdigit():
        return int(tail[1])
    return OLLAMA_PORT


def find_ollama() -> str | None:
    """ollama の実行ファイル。PATH に無ければ Windows の既定のインストール先も見る。"""
    found = shutil.which("ollama")
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA")
    if local:
        exe = Path(local) / "Programs" / "Ollama" / "ollama.exe"
        if exe.exists():
            return str(exe)
    return None


def start_ollama() -> subprocess.Popen[bytes] | None:
    """Ollama が止まっていれば ollama serve を裏で起動する。もう動いていれば何もしない(None)。"""
    port = ollama_port()
    if port_open(port):
        say(f"Ollama はもう動いています({port})。それを使います")
        return None
    exe = find_ollama()
    if exe is None:
        say("Ollama が見つかりません。エヴァと話すなら Ollama を入れてください(画面は動きます)")
        return None
    # 窓は出さない(ログは要らない。困ったら手で ollama serve して見る)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    say("Ollama が止まっているので、裏で起動します(ollama serve)")
    proc: subprocess.Popen[bytes] = subprocess.Popen(
        [exe, "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )
    deadline = time.monotonic() + OLLAMA_WAIT_SECONDS
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            say("Ollama がすぐ止まりました。手で ollama serve を実行してエラーを見てください")
            return None
        if port_open(port):
            say("Ollama の準備ができました")
            return proc
        time.sleep(0.5)
    say(f"{OLLAMA_WAIT_SECONDS:.0f} 秒待っても Ollama が開きません。先に進みます")
    return proc


def npm() -> str:
    # Windows の npm は npm.cmd。shell=True を使わずに済むよう実体の名前で呼ぶ
    found = shutil.which("npm")
    if not found:
        sys.exit("npm が見つかりません。Node.js 22 を入れてから、もう一度実行してください")
    return found


def run(cmd: list[str], cwd: Path) -> None:
    say(" ".join(cmd))
    result = subprocess.run(cmd, cwd=cwd, check=False)
    if result.returncode != 0:
        sys.exit(f"失敗しました(終了コード {result.returncode}): {' '.join(cmd)}")


def git_pull() -> None:
    if not (ROOT / ".git").exists():
        say("git リポジトリではないので pull は飛ばします")
        return
    # 早送りできるときだけ取り込む。手元にコミットや衝突があれば止めて知らせる(勝手にマージしない)
    result = subprocess.run(["git", "pull", "--ff-only"], cwd=ROOT, check=False)
    if result.returncode != 0:
        sys.exit(
            "git pull が止まりました。手元の変更やブランチを確かめてください"
            "(手元の変更のまま試すなら --no-pull)"
        )


def install_deps() -> None:
    if needs_install(PY_DEPS, PY_STAMP):
        say("コアの依存が変わったので入れ直します")
        run([sys.executable, "-m", "pip", "install", "-q", "-e", ".[dev]"], cwd=CORE_DIR)
        write_stamp(PY_DEPS, PY_STAMP)
    else:
        say("コアの依存は前回のまま")
    if needs_install(JS_DEPS, JS_STAMP):
        say("画面の依存が変わったので入れ直します")
        run([npm(), "install"], cwd=APP_DIR)
        write_stamp(JS_DEPS, JS_STAMP)
    else:
        say("画面の依存は前回のまま")


def start_core() -> subprocess.Popen[bytes] | None:
    if port_open(CORE_PORT):
        say(f"コアはもう動いています(127.0.0.1:{CORE_PORT})。それを使います")
        return None
    # scripts/dev.py と同じ起動。dev.py を挟むと、止めるときに孫プロセス(コア本体)が残るので直接呼ぶ
    cmd = [sys.executable, "-m", "sentinel_core", "--dev"]
    # 別ウィンドウにするとコアのログとアプリのログが混ざらない(Windows だけの旗。他の OS では 0)
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if os.name == "nt" else 0
    say("コアを起動します(別ウィンドウ)")
    proc: subprocess.Popen[bytes] = subprocess.Popen(cmd, cwd=CORE_DIR, creationflags=flags)
    deadline = time.monotonic() + CORE_WAIT_SECONDS
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            sys.exit("コアが起動直後に止まりました。コアのウィンドウのエラーを見てください")
        if port_open(CORE_PORT):
            say("コアの準備ができました")
            return proc
        time.sleep(0.5)
    # 待ちきれなくてもアプリは後からつながり直せる(学習ノート 29)ので先へ進む
    say(f"{CORE_WAIT_SECONDS:.0f} 秒待ってもコアが開きません。アプリは先に起動します")
    return proc


def stop(proc: subprocess.Popen[bytes] | None, name: str) -> None:
    if proc is None or proc.poll() is not None:
        return
    say(f"{name}を止めます")
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


def main() -> None:
    ap = argparse.ArgumentParser(description="SENTINEL をまとめて開発起動する")
    ap.add_argument("--no-pull", action="store_true", help="git pull をしない")
    ap.add_argument("--no-install", action="store_true", help="依存の確認・入れ直しをしない")
    ap.add_argument("--no-ollama", action="store_true", help="止まっていても Ollama を起動しない")
    ap.add_argument("--browser", action="store_true", help="Tauri でなく npm run dev(ブラウザ)")
    args = ap.parse_args()

    if not args.no_pull:
        git_pull()
    if not args.no_install:
        install_deps()
    if port_open(VITE_PORT):
        sys.exit(
            f"{VITE_PORT} 番がもう使われています。"
            "別の npm run dev / tauri dev を止めてから実行してください"
        )

    ollama = None if args.no_ollama else start_ollama()
    core: subprocess.Popen[bytes] | None = None
    try:
        # コアが起動に失敗して止まっても(sys.exit)、finally で自分が起動した Ollama は止める
        core = start_core()
        script = "dev" if args.browser else "tauri"
        cmd = [npm(), "run", script] + ([] if args.browser else ["dev"])
        if args.browser:
            say(f"ブラウザで http://localhost:{VITE_PORT} を開いてください")
        say(" ".join(cmd))
        subprocess.run(cmd, cwd=APP_DIR, check=False)
    except KeyboardInterrupt:
        pass
    finally:
        stop(core, "コア")
        # 自分で起動した Ollama だけ止める(もとから動いていたものは触らない)
        stop(ollama, "Ollama")


if __name__ == "__main__":
    main()
