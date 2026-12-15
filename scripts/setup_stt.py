"""音声入力(STT、ADR 0125)に要るものを、この PC に入れる。

使い方(リポジトリ直下から。コアの仮想環境の python で動かす):
  core\\.venv\\Scripts\\python.exe scripts\\setup_stt.py

やること:
  1. Python パッケージ(sherpa-onnx・numpy・sounddevice)をコアの仮想環境に pip で入れる
     (= pip install -e "core[stt]")
  2. 話し始め・終わりを見る silero_vad.onnx と、音声認識のモデルを
     {APP_DATA}/sentinel/stt/ に入れる(どれも sherpa-onnx 公式の GitHub Releases から)
  3. モデルに付いてくる日本語の見本の音声で、試しに1回聞き取る

オプション:
  --models M,M   入れるモデル(既定 qwen3-asr-0.6b)。名前は --list で見られる
  --all          GitHub から取れるモデルを全部入れる(比べるとき用。合わせて約 1.6GB)
  --list         モデルの一覧と、入っているかを表示して終わる
  --dir D        置き場所を変える(変えたら config の stt.dir にも同じ場所を書く)
  --skip-pip     pip の段階を飛ばす

ここで取ってくるファイルは、どれも git に入れない(.onnx は CI で防ぐ)。
"""

from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from sentinel_core.settings import Settings
from sentinel_core.stt.models import (
    DEFAULT_MODEL,
    MODELS,
    VAD_URL,
    ModelSpec,
    is_installed,
    model_dir,
    stt_dir,
    vad_path,
)

REPO = Path(__file__).resolve().parent.parent


def pip_install() -> None:
    """core の [stt] のおまけ依存を入れる(pyproject.toml の optional-dependencies)。"""
    print("== 1. sherpa-onnx などを入れます")
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-e", f"{REPO / 'core'}[stt]"], check=True
    )


def _download(url: str, dest: Path) -> None:
    """進み具合を出しながらダウンロードする。"""

    def report(blocks: int, block_size: int, total: int) -> None:
        if total > 0:
            done = min(blocks * block_size, total)
            print(f"\r   {done / 1e6:7.1f} / {total / 1e6:.1f} MB", end="", flush=True)

    urllib.request.urlretrieve(url, dest, reporthook=report)
    print()


def install_vad(base: Path) -> None:
    path = vad_path(base)
    if path.exists():
        print(f"   silero_vad.onnx は入っています({path})")
        return
    print("   silero_vad.onnx を取ってきます")
    base.mkdir(parents=True, exist_ok=True)
    _download(VAD_URL, path)


def install_model(base: Path, spec: ModelSpec) -> None:
    if is_installed(base, spec):
        print(f"   {spec.id} は入っています({model_dir(base, spec)})")
        return
    if spec.url is None:
        print(
            f"   {spec.id} は自動で取れません。自分でダウンロードして "
            f"{model_dir(base, spec)} に置いてください(MAINTENANCE.md「声で話す」)"
        )
        return
    print(f"   {spec.id} を取ってきます(約 {spec.size_mb} MB)")
    (base / "models").mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "model.tar.bz2"
        _download(spec.url, archive)
        print("   展開しています…")
        with tarfile.open(archive, "r:bz2") as tar:
            # filter="data": 書庫の中の変なパス(../ や絶対パス)でフォルダの外に書かせない
            tar.extractall(base / "models", filter="data")
    if not is_installed(base, spec):
        raise SystemExit(f"展開したのにファイルが揃っていません: {model_dir(base, spec)}")


async def try_transcribe(base: Path, spec: ModelSpec) -> None:
    """モデルに付いてくる日本語の見本(test_wavs/ja*.wav)を1つ聞き取らせる。"""
    from sentinel_core.stt.audio import read_wav
    from sentinel_core.stt.sherpa_engine import SherpaOnnxEngine

    samples = sorted((model_dir(base, spec) / "test_wavs").glob("ja*.wav"))
    if not samples:
        print(f"   {spec.id}: 日本語の見本が無いので試しは飛ばします")
        return
    engine = SherpaOnnxEngine(base, spec)
    result = await engine.transcribe(read_wav(samples[0].read_bytes()))
    print(
        f"   {spec.id}: 「{result.text}」"
        f"(音声 {result.audio_seconds:.1f}秒 → {result.elapsed_ms} ms、"
        f"読み込み {result.load_ms} ms)"
    )
    await engine.unload()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--models", default=DEFAULT_MODEL)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--dir", default=None)
    ap.add_argument("--skip-pip", action="store_true")
    args = ap.parse_args()

    settings = Settings.load()
    base = stt_dir(settings.data_dir, args.dir or settings.data["stt"].get("dir"))

    if args.list:
        for spec in MODELS.values():
            mark = "入っている" if is_installed(base, spec) else "-"
            print(f"{spec.id:16} {mark:6} 約{spec.size_mb:5} MB  {spec.note}")
        return

    if args.all:
        specs = [m for m in MODELS.values() if m.url]
    else:
        names = [n.strip() for n in args.models.split(",") if n.strip()]
        unknown = [n for n in names if n not in MODELS]
        if unknown:
            raise SystemExit(f"知らないモデル: {', '.join(unknown)}(--list で一覧)")
        specs = [MODELS[n] for n in names]

    if not args.skip_pip:
        pip_install()
    print(f"== 2. モデルを {base} に入れます")
    install_vad(base)
    for spec in specs:
        install_model(base, spec)
    print("== 3. 試しに聞き取ります")
    for spec in specs:
        if is_installed(base, spec):
            asyncio.run(try_transcribe(base, spec))
    print("終わりました。自分の声で比べるには scripts/bench_stt.py record → run")


if __name__ == "__main__":
    main()
