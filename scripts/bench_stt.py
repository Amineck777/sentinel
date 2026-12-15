"""自分の声で、音声認識のモデルを比べる(ADR 0125 PR1。どのモデルを使うか決めるため)。

使い方(リポジトリ直下から。先に scripts/setup_stt.py --all でモデルを入れておく):
  1. 録音する(読み上げる文が1つずつ出る。Enter で録音開始、もう一度 Enter で止める)
       core\\.venv\\Scripts\\python.exe scripts\\bench_stt.py record
  2. 比べる(入っているモデルを全部試して、表を出す)
       core\\.venv\\Scripts\\python.exe scripts\\bench_stt.py run
     アプリ(と Ollama の e4b)を起動したままで測ると、ふだん使うときの速さに近くなる

マイクで聞く流れ(PR2)を試す(Enter で聞き始め、黙ると自動で終わって文字が出る。チャットには送らない):
       core\\.venv\\Scripts\\python.exe scripts\\bench_stt.py listen

run のオプション:
  --models M,M   比べるモデル(既定: 入っているもの全部)
  --threads N    CPU の数(既定: config の stt.threads)
  --no-vad       録音の前後の無音を落とさない(既定は落とす。本番と同じ)
  --no-gain      小さい録音を持ち上げない(既定は持ち上げる。本番と同じ)
  --detail       1文ずつの聞き取り結果も出す
  --hotwords W,W 出てきやすい言葉のヒント(既定: config の stt.hotwords と replace の直し先)。
                 対応しているのは Qwen3-ASR だけ。例: --hotwords エヴァ
                 ヒントは他の言葉の聞き取りを崩すこともある(見本の文で「持ち合わせ」が「用い合わせ」に
                 なった)ので、ありとなしの両方で測ってから config に入れる
聞き取った文には config の stt.replace(言い直し辞書)を当ててから採点する
(本番で送る文と同じにするため)。

録音は {APP_DATA}/sentinel/stt/bench/ に置く(自分の声なので git にもネットにも出さない)。
正解の文は同じ場所の refs.tsv(ファイル名<TAB>文)。言い間違えたら refs.tsv を直せばよい。
"""

from __future__ import annotations

import argparse
import asyncio
import os
import statistics
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from sentinel_core.settings import Settings
from sentinel_core.stt.audio import normalize_gain, peak_ratio, read_wav, to_wav
from sentinel_core.stt.base import Audio
from sentinel_core.stt.cer import cer, total_cer
from sentinel_core.stt.models import MODELS, ModelSpec, is_installed, stt_dir, vad_path
from sentinel_core.stt.sherpa_engine import SherpaOnnxEngine
from sentinel_core.stt.textfix import apply_replacements, hotwords_from

RATE = 16000  # 録音のサンプリング周波数(VAD と同じ)

# 読み上げる文。ふだんエヴァに話しかけそうな言い回しと、聞き間違えやすい言葉
# (名前・カタカナ・数字・日付・「調べて」)を混ぜる。--sentences でファイルから差し替えられる
DEFAULT_SENTENCES = [
    "エヴァ、おはよう。今日の予定を教えて。",
    "ただいま。今日はちょっと疲れたよ。",
    "明日の天気を調べて。",
    "十五分後に声をかけて。",
    "デスクトップのメモをドキュメントフォルダに移して。",
    "この前話したゲームの続き、覚えてる？",
    "SENTINEL の音声入力を試しているところだよ。",
    "うん、それでお願い。",
    "十二月二十四日の夜は空いてるかな。",
    "VOICEVOX の声の高さを少し上げたい。",
    "なんか眠くなってきたから、三十分だけ休むね。",
    "エヴァはどう思う？正直に言っていいよ。",
]


def bench_dir(settings: Settings) -> Path:
    return stt_dir(settings.data_dir, settings.data["stt"].get("dir")) / "bench"


# ---------- 録音 ----------


def record_one() -> Audio:
    """Enter で始め、もう一度 Enter で止める。16kHz・モノラル・16bit。"""
    import sounddevice as sd

    chunks: list[bytes] = []
    stop = threading.Event()

    def callback(indata: object, frames: int, time: object, status: object) -> None:
        chunks.append(bytes(indata))  # type: ignore[call-overload]

    input("   Enter で録音を始めます…")
    with sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", callback=callback):
        # マイクが実際に音を送り始めるまで待ってから合図する(開いた直後は音が来ないことがある)
        while not chunks:
            sd.sleep(20)
        sd.sleep(200)
        print("   ● 録音中。話してください。話し終わったら Enter")
        threading.Thread(target=lambda: (input(), stop.set()), daemon=True).start()
        stop.wait()
    return Audio(pcm=b"".join(chunks), sample_rate=RATE)


def cmd_record(args: argparse.Namespace, settings: Settings) -> None:
    out = bench_dir(settings)
    out.mkdir(parents=True, exist_ok=True)
    sentences = DEFAULT_SENTENCES
    if args.sentences:
        sentences = [
            s.strip() for s in Path(args.sentences).read_text("utf-8").splitlines() if s.strip()
        ]
    print(f"{len(sentences)} 文を録音します。ふだんエヴァに話すときの声と距離で読んでください。")
    rows: list[str] = []
    for i, text in enumerate(sentences, 1):
        print(f"\n[{i}/{len(sentences)}] 「{text}」")
        audio = record_one()
        name = f"{i:02d}.wav"
        (out / name).write_bytes(to_wav(audio))
        rows.append(f"{name}\t{text}")
        level = peak_ratio(audio)
        print(f"   保存しました({audio.seconds:.1f}秒、音の大きさ {level * 100:.0f}%)")
        if level < 0.05:
            print(
                "   ⚠ 音がとても小さいです。Windows の「設定 → システム → サウンド → 入力」で"
                "マイクの音量を上げると、聞き取りが良くなります"
            )
    (out / "refs.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(f"\n録音は {out} にあります。次は: scripts\\bench_stt.py run")


# ---------- 比べる ----------


@dataclass
class Row:
    model: str
    cer: float
    mean_s: float
    max_s: float
    rtf: float  # 聞き取りにかかった時間 ÷ 音声の長さ(小さいほど速い)
    load_s: float
    ram_mb: float
    details: list[tuple[str, str, str, float]]


def _rss_mb() -> float:
    """このプロセスが使っている RAM(MB)。psutil はコアの依存に入っている。"""
    import psutil

    return float(psutil.Process(os.getpid()).memory_info().rss) / 1e6


def load_refs(folder: Path) -> list[tuple[str, str]]:
    refs = folder / "refs.tsv"
    if not refs.exists():
        raise SystemExit(f"{refs} がありません。先に record で録音してください")
    out = []
    for line in refs.read_text("utf-8").splitlines():
        if "\t" in line:
            name, text = line.split("\t", 1)
            out.append((name.strip(), text.strip()))
    return out


async def bench_model(
    base: Path,
    spec: ModelSpec,
    clips: list[tuple[str, str, Audio]],
    threads: int,
    hotwords: list[str],
    replace: dict[str, str],
) -> Row:
    engine = SherpaOnnxEngine(base, spec, threads=threads, hotwords=hotwords)
    before = _rss_mb()
    # 1回目は読み込みを含むので、まず読み込みだけ測る(1つ目の録音で)
    first = await engine.transcribe(clips[0][2])
    ram = _rss_mb() - before
    times: list[float] = []
    audio_total = 0.0
    pairs: list[tuple[str, str]] = []
    details: list[tuple[str, str, str, float]] = []
    for name, ref, audio in clips:
        r = await engine.transcribe(audio)
        times.append(r.elapsed_ms / 1000)
        audio_total += r.audio_seconds
        text = apply_replacements(r.text, replace)  # 本番と同じく言い直し辞書を当てる
        pairs.append((ref, text))
        details.append((name, ref, text, cer(ref, text)))
    await engine.unload()
    return Row(
        model=spec.id,
        cer=total_cer(pairs),
        mean_s=statistics.mean(times),
        max_s=max(times),
        rtf=sum(times) / audio_total if audio_total else 0.0,
        load_s=first.load_ms / 1000,
        ram_mb=ram,
        details=details,
    )


def cmd_run(args: argparse.Namespace, settings: Settings) -> None:
    folder = bench_dir(settings)
    base = stt_dir(settings.data_dir, settings.data["stt"].get("dir"))
    threads = args.threads or int(settings.data["stt"].get("threads") or 4)
    if args.models:
        specs = [MODELS[n.strip()] for n in args.models.split(",") if n.strip()]
    else:
        specs = [m for m in MODELS.values() if is_installed(base, m)]
    specs = [s for s in specs if is_installed(base, s)]
    if not specs:
        raise SystemExit("比べるモデルがありません。scripts/setup_stt.py --all で入れてください")

    vad = None
    if not args.no_vad:
        from sentinel_core.stt.vad import SileroVad

        stt_cfg = settings.data["stt"]
        vad = SileroVad(
            vad_path(base),
            threshold=float(stt_cfg["vad_threshold"]),
            end_silence_ms=int(stt_cfg["end_silence_ms"]),
        )
    clips: list[tuple[str, str, Audio]] = []
    levels: list[float] = []
    for name, ref in load_refs(folder):
        audio = read_wav((folder / name).read_bytes())
        levels.append(peak_ratio(audio))
        if not args.no_gain:
            audio = normalize_gain(audio)  # 本番と同じく、小さい録音を持ち上げてから
        if vad is not None:
            trimmed = vad.speech_only(audio)
            audio = trimmed if trimmed.seconds > 0 else audio
        clips.append((name, ref, audio))
    total = sum(c[2].seconds for c in clips)
    mean_level = statistics.mean(levels) if levels else 0.0
    print(f"録音の音の大きさ: 平均 {mean_level * 100:.1f}%(最大を100%として)")
    if mean_level < 0.05:
        print(
            "⚠ マイクの音がとても小さいです。"
            "Windows のマイクの音量を上げると、聞き取りが良くなります"
        )
    print(f"{len(clips)} 文(合計 {total:.1f}秒)を {len(specs)} モデルで比べます(CPU {threads})\n")

    stt_cfg = settings.data["stt"]
    replace: dict[str, str] = dict(stt_cfg.get("replace") or {})
    if args.hotwords is None:
        # 既定: 本番と同じく config のヒントと辞書の直し先
        hotwords = hotwords_from(replace, stt_cfg.get("hotwords") or [])
    else:
        hotwords = [w.strip() for w in args.hotwords.split(",") if w.strip()]
    print(f"言葉のヒント: {', '.join(hotwords) or 'なし'}(Qwen3-ASR だけが使う)\n")

    rows = []
    for spec in specs:
        print(f"- {spec.id} …", flush=True)
        rows.append(asyncio.run(bench_model(base, spec, clips, threads, hotwords, replace)))

    print(
        "\n| モデル | CER(低いほど正確) | 1文の平均 | 1文の最大 | 速さ(RTF) | 読み込み | RAM 増 |"
    )
    print("|---|---|---|---|---|---|---|")
    for r in sorted(rows, key=lambda r: r.cer):
        print(
            f"| {r.model} | {r.cer * 100:.1f}% | {r.mean_s:.2f}秒 | {r.max_s:.2f}秒 "
            f"| {r.rtf:.2f} | {r.load_s:.1f}秒 | {r.ram_mb:.0f} MB |"
        )
    print("\n目安: CER 10% 以下・1文の平均 1.0秒以下なら合格(設計書 §4)。")
    print("採点: 句読点・空白・全角半角・漢数字と算用数字の違い(十五分=15分)は誤りにしない。")
    if args.detail:
        for r in rows:
            print(f"\n## {r.model}")
            for name, ref, hyp, c in r.details:
                mark = "  " if c == 0 else "✗ "
                print(f"{mark}{name} {c * 100:5.1f}%  正解「{ref}」\n{'':12}聞取「{hyp}」")


# ---------- マイクで聞く流れを試す(PR2) ----------


def cmd_listen(args: argparse.Namespace, settings: Settings) -> None:
    """本番と同じ VoiceListener で、マイク → 話し終わりの自動判定 → 文字 までを試す。"""
    from sentinel_core.events import EventHub
    from sentinel_core.stt.detector import SileroDetector
    from sentinel_core.stt.factory import make_stt_engine
    from sentinel_core.stt.listener import VoiceListener
    from sentinel_core.stt.mic import SoundDeviceMic, list_input_devices
    from sentinel_core.stt.vad import SileroVad

    cfg = settings.data["stt"]
    base = stt_dir(settings.data_dir, cfg.get("dir"))
    engine = make_stt_engine(cfg, settings.data_dir)
    if engine is None:
        raise SystemExit("config の stt.engine が none です")
    print("マイク一覧(config の stt.mic_device に番号を書くと選べる):")
    for d in list_input_devices():
        print(f"  {d['id']:3} {'*' if d['default'] else ' '} {d['name']}")
    vad = SileroVad(
        vad_path(base),
        threshold=float(cfg["vad_threshold"]),
        end_silence_ms=int(cfg["end_silence_ms"]),
    )

    async def run() -> None:
        hub = EventHub()
        q = hub.subscribe()
        listener = VoiceListener(
            engine=engine,
            hub=hub,
            start_chat=lambda text, info: print(f"\n   → チャットへ送る文「{text}」 {info}"),
            mic_factory=lambda: SoundDeviceMic(cfg.get("mic_device")),
            detector_factory=lambda: SileroDetector(
                vad_path(base),
                threshold=float(cfg["vad_threshold"]),
                end_silence_ms=int(cfg["end_silence_ms"]),
            ),
            trimmer=vad.speech_only,
            cfg=cfg,
        )
        loop = asyncio.get_running_loop()
        while True:
            line = await loop.run_in_executor(None, input, "\nEnter で聞き始めます(q で終わる): ")
            if line.strip().lower() == "q":
                break
            await listener.start("toggle")
            while True:
                ev = await q.get()
                if ev is None:
                    break
                st = ev["state"]
                if st == "level":
                    bar = "#" * int(ev["level"] * 30)
                    print(f"\r   音量 {bar:<30}", end="", flush=True)
                elif st == "listening":
                    print("   ● 聞いています。話してください(黙ると自動で終わります)")
                elif st == "transcribing":
                    print(f"\n   文字にしています…({ev.get('reason')})")
                elif st == "text":
                    print(f"   聞き取り「{ev['text']}」")
                elif st == "empty":
                    print(f"   (送らない聞き取り: 「{ev.get('raw_text')}」)")
                elif st == "error":
                    print(f"   ⚠ {ev['message']}")
                elif st == "idle":
                    if ev.get("reason") == "no_speech":
                        print("\n   話し声が無かったので取りやめました")
                    break
        await listener.aclose()

    asyncio.run(run())


def main() -> None:
    if sys.platform == "win32":
        # Windows の古いコンソールでも日本語と記号が化けないように
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record", help="読み上げる文を録音する")
    rec.add_argument("--sentences", help="読み上げる文を1行に1つ書いたファイル")
    run = sub.add_parser("run", help="入っているモデルで聞き取って比べる")
    run.add_argument("--models")
    run.add_argument("--threads", type=int, default=0)
    run.add_argument("--no-vad", action="store_true")
    run.add_argument("--no-gain", action="store_true")
    run.add_argument("--detail", action="store_true")
    run.add_argument("--hotwords", default=None)
    sub.add_parser("listen", help="マイクで聞く流れ(自動で話し終わりを見る)を試す")
    args = ap.parse_args()
    settings = Settings.load()
    if args.cmd == "record":
        cmd_record(args, settings)
    elif args.cmd == "listen":
        cmd_listen(args, settings)
    else:
        cmd_run(args, settings)


if __name__ == "__main__":
    main()
