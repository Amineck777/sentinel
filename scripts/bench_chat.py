"""チャットの返事の遅さを計測する(「返事が遅く感じる」の原因を数字で見る)。

2つの使い方がある(リポジトリ直下で。Windows は1行ずつ):

1) report: ふだんの会話で記録された「段階ごとの時間」を集計する
    core\\.venv\\Scripts\\python.exe scripts\\bench_chat.py report
    core\\.venv\\Scripts\\python.exe scripts\\bench_chat.py report --limit 50 --json
   - コアは返事のたびに、検索・記憶・内面メモ・LLM の待ち・生成・声の合成の時間を
     観測ログ(sentinel.db の turn_logs.timings)へ残している(sentinel_core/turn_timing.py)
   - ここではその中央値・遅い側(90%点)・最大を表にし、どこで待たされているかを並べる
   - DB は読むだけ(書き換えない)。アプリを起動したままでも読める

2) ollama: Ollama だけを直接たたいて、モデル側の時間を細かく見る
    core\\.venv\\Scripts\\python.exe scripts\\bench_chat.py ollama --model eva
    core\\.venv\\Scripts\\python.exe scripts\\bench_chat.py ollama --model eva --cold
    core\\.venv\\Scripts\\python.exe scripts\\bench_chat.py ollama --system-file <system.md>
   - OpenAI 互換の口では分からない「モデルの読み込み時間」「送った文を読む時間(prompt eval)」
     「1秒に何トークン書けるか」を、Ollama 本来の API(/api/chat)で測る
   - 同じ文を2回送ると、2回目は前回の読み取り(KV キャッシュ)を使い回せるので速くなる。
     system の前の方(人格のすぐ後ろ)が毎回変わると使い回せない。今のコアは「内面メモ」を
     そこに入れているので、毎ターン読み直しになっているはず。それを3通りの送り方で比べる
   - --cold は最初にモデルを外して(keep_alive=0)、読み込みからの時間も測る
     (5分しゃべらないと Ollama は既定でモデルを外す。その後の1通目の遅さが分かる)
   - 会話の履歴には何も残らない(コアを通さないため)

3) models: 複数のモデルを同じ条件で順に測り、1つの表で比べる(ベースモデルの比較。2026-12-12〜)
    core\\.venv\\Scripts\\python.exe scripts\\bench_chat.py models eva eva-26b eva-q9 --pack eva
   - モデルごとに「ほかのモデルを全部外す → 読み込みからの1通目(冷えた状態)→ 温まった状態で
     3通」を測る。前のモデルが VRAM に残っていると次のモデルが不利になるので、毎回外す
   - 読み込み時間・最初の字までの時間・1秒に書ける量・GPU と RAM への載り方(VRAM と RAM の量)・
     PC 全体のメモリの使用量を並べ、採用の目安(BAR_*)に届いているかを ○/× で出す
   - --pack を付けると、その Pack の人格の文(file モードなら persona/system.md)を使う
   - アプリ(声・アバター)を起動したまま測る。ふだんの使い方で VRAM を取り合う状態を見るため

結果はどれも Markdown の表で出す。手入れ帳(MAINTENANCE.md)や PR にそのまま貼れる。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import httpx

# リポジトリの core/ を読み込めるようにする(core\.venv から動かす前提だが、念のため)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from sentinel_core.settings import Settings  # noqa: E402
from sentinel_core.turn_timing import LABELS  # noqa: E402

# ---------------------------------------------------------------------------
# 1) report: 観測ログの集計
# ---------------------------------------------------------------------------

# 表に出す順。marks は「ターン開始から何 ms 後」、spans は「何 ms かかった」
MARK_ORDER = (
    "prompt",
    "llm_first",
    "first_token",
    "llm_done",
    "first_audio",
    "audio_done",
    "total",
)
SPAN_ORDER = ("probe", "search", "history", "recall", "affect", "save", "tts_first", "tts_total")


def _pct(values: list[int], p: float) -> int:
    """p 分位(0〜1)。件数が少ないときは近い方の値をそのまま使う。"""
    s = sorted(values)
    return s[min(len(s) - 1, round(p * (len(s) - 1)))]


def _row(name: str, values: list[int]) -> str:
    return (
        f"| {name} | {len(values)} | {int(statistics.median(values))} | "
        f"{_pct(values, 0.9)} | {max(values)} |"
    )


def load_turns(db: Path, limit: int) -> list[dict[str, Any]]:
    """観測ログのうち、段階ごとの時間があるものを新しい順に読む(読み取り専用で開く)。"""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        cols = {r["name"] for r in con.execute("PRAGMA table_info(turn_logs)")}
        if "timings" not in cols:
            raise SystemExit(
                "この DB にはまだ段階ごとの時間がありません。新しいコアを1回起動して、"
                "何回か話しかけてからもう一度実行してください。"
            )
        rows = con.execute(
            "SELECT started_at, model, total_ms, prompt_tokens, completion_tokens, error, "
            "timings FROM turn_logs WHERE timings IS NOT NULL ORDER BY rowid DESC LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        con.close()
    out = []
    for r in rows:
        d = dict(r)
        d["timings"] = json.loads(d["timings"])
        out.append(d)
    return out


def report(turns: list[dict[str, Any]]) -> str:
    """集計の Markdown。数字はすべてミリ秒。"""
    if not turns:
        return "段階ごとの時間がある返事がまだありません。アプリで何回か話しかけてください。"
    lines = [
        f"# 返事の時間の集計(直近 {len(turns)} 件、単位 ms)",
        "",
        f"期間: {turns[-1]['started_at']} 〜 {turns[0]['started_at']}",
        "",
        "## いつ起きたか(話しかけてから何 ms 後)",
        "",
        "| 出来事 | 件数 | 中央値 | 90%点 | 最大 |",
        "|---|---:|---:|---:|---:|",
    ]
    for key in MARK_ORDER:
        vals = [t["timings"]["marks"][key] for t in turns if key in t["timings"].get("marks", {})]
        if vals:
            lines.append(_row(LABELS.get(key, key), vals))
    # LLM の待ち = 送る文ができてから最初のかけらが届くまで(読み込み + 送った文を読む時間)
    waits = [
        t["timings"]["marks"]["llm_first"] - t["timings"]["marks"]["prompt"]
        for t in turns
        if {"llm_first", "prompt"} <= t["timings"].get("marks", {}).keys()
    ]
    # 生成 = 最初のかけらから書き終わるまで
    gens = [
        t["timings"]["marks"]["llm_done"] - t["timings"]["marks"]["llm_first"]
        for t in turns
        if {"llm_done", "llm_first"} <= t["timings"].get("marks", {}).keys()
    ]
    lines += [
        "",
        "## どれだけかかったか",
        "",
        "| 段階 | 件数 | 中央値 | 90%点 | 最大 |",
        "|---|---:|---:|---:|---:|",
    ]
    if waits:
        lines.append(_row("LLM の待ち(送ってから最初の字)", waits))
    if gens:
        lines.append(_row("LLM の生成(最初の字から書き終わり)", gens))
    for key in SPAN_ORDER:
        vals = [t["timings"]["spans"][key] for t in turns if key in t["timings"].get("spans", {})]
        if vals:
            label = "モデル状態の確認" if key == "probe" else LABELS.get(key, key)
            lines.append(_row(label, vals))

    # 速さとモデルの状態
    speeds = []
    for t in turns:
        m = t["timings"].get("marks", {})
        n = t.get("completion_tokens")
        if n and {"llm_done", "llm_first"} <= m.keys() and m["llm_done"] > m["llm_first"]:
            speeds.append(n * 1000 / (m["llm_done"] - m["llm_first"]))
    prompts = [t["prompt_tokens"] for t in turns if t.get("prompt_tokens")]
    loaded = [t["timings"]["loaded"] for t in turns if "loaded" in t["timings"]]
    gpu = [t["timings"]["gpu_percent"] for t in turns if t["timings"].get("gpu_percent")]
    lines += ["", "## モデルの様子", ""]
    if speeds:
        lines.append(f"- 書く速さ: 中央値 {statistics.median(speeds):.1f} トークン/秒")
    if prompts:
        lines.append(
            f"- 送った文の長さ: 中央値 {int(statistics.median(prompts))} トークン"
            f"(最大 {max(prompts)})"
        )
    if loaded:
        cold = loaded.count(False)
        lines.append(
            f"- モデルの読み込みから始まった返事: {cold} / {len(loaded)} 件"
            "(多いなら、しばらく話さないうちにモデルが外れている)"
        )
    if gpu:
        lines.append(
            f"- GPU に載っている割合: 最小 {min(gpu)}% / 中央値 {int(statistics.median(gpu))}%"
            "(100% 未満なら一部が CPU で動いていて遅い)"
        )
    errors = sum(1 for t in turns if t.get("error"))
    if errors:
        lines.append(f"- エラーになった返事: {errors} 件")
    lines += ["", "## 読み方", "", *_hints(turns, waits, gens)]
    return "\n".join(lines)


def _hints(turns: list[dict[str, Any]], waits: list[int], gens: list[int]) -> list[str]:
    """数字から、まず疑う場所を短く挙げる(決めつけではなく、次に見る場所の案内)。"""
    hints: list[str] = []
    first = [
        t["timings"]["marks"]["first_token"]
        for t in turns
        if "first_token" in t["timings"]["marks"]
    ]
    if first:
        hints.append(
            f"- 体感に一番効くのは「画面に最初の字」(中央値 {int(statistics.median(first))}ms)。"
            "その内訳が下の通り"
        )
    if waits:
        hints.append(
            f"- LLM の待ち(中央値 {int(statistics.median(waits))}ms): モデルの読み込み直し・"
            "送った文を読む時間・GPU に載り切らない、のどれか。`bench_chat.py ollama` で切り分ける"
        )
    recall = [t["timings"]["spans"]["recall"] for t in turns if "recall" in t["timings"]["spans"]]
    if recall and statistics.median(recall) > 300:
        hints.append(
            "- 記憶を思い出すのに時間がかかっている。埋め込み(CPU)か SQLite の検索。"
            "config の memory.embed_timeout_sec が上限"
        )
    search = [t["timings"]["spans"]["search"] for t in turns if "search" in t["timings"]["spans"]]
    if search:
        hints.append(
            f"- 検索したターン {len(search)} 件(中央値 {int(statistics.median(search))}ms)は"
            "検索の分だけ遅い(決まった一言で待ち時間を埋めている)"
        )
    audio = [
        t["timings"]["marks"]["first_audio"] - t["timings"]["marks"]["first_token"]
        for t in turns
        if {"first_audio", "first_token"} <= t["timings"]["marks"].keys()
    ]
    if audio:
        hints.append(
            f"- 声は字より中央値 {int(statistics.median(audio))}ms 遅れて出る"
            "(1文目が閉じるまで待つ + 1文目の合成)"
        )
    if gens:
        hints.append(f"- 書き終わりまで中央値 {int(statistics.median(gens))}ms。長い返事ほど伸びる")
    return hints


# ---------------------------------------------------------------------------
# 2) ollama: モデル側の時間を直接測る
# ---------------------------------------------------------------------------

DEFAULT_PERSONA = (
    "あなたはエヴァ。落ち着いたメイドで、利用者を「マスター」と呼ぶ。一人称は「私」。"
    "丁寧だが短く、相手の気持ちをくみ取って話す。"
) * 12  # 実際の人格の文に近い長さ(約 1,000 字)にするため繰り返す

DEFAULT_MEMORY = "\n".join(
    f"- マスターについて覚えていること {i}: 仕事は平日が忙しく、夜にゆっくり話すのが好き。"
    for i in range(12)
)

HISTORY_PAIRS = [
    ("ただいま", "おかえりなさいませ、マスター。今日もお疲れさまでした。"),
    ("今日は会議が長かったよ", "それは大変でしたね。少し休まれてはいかがですか。"),
    ("夕飯は何がいいかな", "温かいものはいかがでしょう。お鍋などはいかがですか。"),
    ("いいね、そうしよう", "かしこまりました。準備のことで何かあればお申し付けください。"),
    ("明日は休みなんだ", "それはよかったです。ゆっくりお過ごしくださいませ。"),
    ("何をしようかな", "たまには散歩などいかがでしょう。気分が変わりますよ。"),
]


def _memo(n: int) -> str:
    """毎ターン変わる内面メモの代わり(中身が変わることが大事。数字で毎回違う文にする)。"""
    return (
        f"## いまの内面メモ\n眠気 {n * 7 % 100}%、気分はおだやか。マスターと話せてうれしい({n})。"
    )


def build_messages(persona: str, memo_at: str, n: int, question: str) -> list[dict[str, str]]:
    """コアと同じ並びの送る文を作る。memo_at は内面メモの置き場所。

    - "head": 今のコアと同じ。人格のすぐ後ろ(= system の前の方)に入れる
    - "tail": 改善案。最後の発言の直前に入れる(前の方が毎回同じになり、使い回せる)
    - "none": 内面メモなし(毎回まったく同じ前置き)
    """
    system = persona
    if memo_at == "head":
        system += "\n\n" + _memo(n)
    system += "\n\n## 覚えていること\n" + DEFAULT_MEMORY
    msgs = [{"role": "system", "content": system}]
    for u, a in HISTORY_PAIRS:
        msgs += [{"role": "user", "content": u}, {"role": "assistant", "content": a}]
    content = question
    if memo_at == "tail":
        content = _memo(n) + "\n\n## マスターの発言\n" + question
    msgs.append({"role": "user", "content": content})
    return msgs


def ollama_chat(
    client: httpx.Client,
    base: str,
    model: str,
    messages: list[dict[str, str]],
    max_tokens: int,
    think_off: bool = True,
) -> dict[str, Any]:
    """/api/chat に流しで送り、最初の字までの時間と、Ollama が返す内訳を返す(ms)。"""
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": True,
        "options": {"num_predict": max_tokens},
    }
    if think_off:
        payload["think"] = False  # コアと同じく思考を切る(config の llm.think=false)
    t0 = time.monotonic()
    first: float | None = None
    final: dict[str, Any] = {}
    with client.stream("POST", f"{base}/api/chat", json=payload) as resp:
        if resp.status_code == 400 and think_off:
            # 思考の切り替えに対応していないモデル。指定を外してやり直す
            resp.read()
            return ollama_chat(client, base, model, messages, max_tokens, think_off=False)
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line:
                continue
            chunk = json.loads(line)
            if first is None and (chunk.get("message") or {}).get("content"):
                first = time.monotonic()
            if chunk.get("done"):
                final = chunk
    total = time.monotonic() - t0
    ns = 1_000_000  # Ollama の時間はナノ秒
    eval_ms = final.get("eval_duration", 0) / ns
    return {
        "first_ms": round((first - t0) * 1000) if first else None,
        "total_ms": round(total * 1000),
        "load_ms": round(final.get("load_duration", 0) / ns),
        "prompt_tokens": final.get("prompt_eval_count", 0),
        "prompt_ms": round(final.get("prompt_eval_duration", 0) / ns),
        "gen_tokens": final.get("eval_count", 0),
        "gen_ms": round(eval_ms),
        "tok_per_s": round(final.get("eval_count", 0) * 1000 / eval_ms, 1) if eval_ms else None,
    }


def ps(client: httpx.Client, base: str) -> list[dict[str, Any]]:
    """今読み込まれているモデル(`ollama ps` と同じ)。"""
    return list(client.get(f"{base}/api/ps", timeout=5).json().get("models") or [])


def ollama_bench(args: argparse.Namespace) -> str:
    base = args.endpoint.rstrip("/")
    base = base[: -len("/v1")] if base.endswith("/v1") else base
    persona = (
        Path(args.system_file).read_text(encoding="utf-8") if args.system_file else DEFAULT_PERSONA
    )
    out = [f"# Ollama の計測(モデル {args.model}、単位 ms)", ""]
    with httpx.Client(timeout=args.timeout) as client:
        if args.cold:
            # モデルを外す(keep_alive=0 の空の依頼)。次の1通目は読み込みから始まる
            client.post(f"{base}/api/generate", json={"model": args.model, "keep_alive": 0})
            time.sleep(2)
        runs: list[tuple[str, dict[str, Any]]] = []
        n = 1
        # 1通目: 読み込み(--cold のとき)+ 全部を読む
        runs.append(
            (
                "1通目(今のコアと同じ並び)",
                ollama_chat(
                    client,
                    base,
                    args.model,
                    build_messages(persona, "head", n, "おすすめの本を教えて"),
                    args.max_tokens,
                ),
            )
        )
        # 2通目: 内面メモの中身だけ変えた(今のコアの毎ターンと同じ)→ メモから後ろを読み直す
        n += 1
        runs.append(
            (
                "2通目 内面メモが変わった(今のコア)",
                ollama_chat(
                    client,
                    base,
                    args.model,
                    build_messages(persona, "head", n, "おすすめの本を教えて"),
                    args.max_tokens,
                ),
            )
        )
        # 3〜4通目: 改善案。メモを最後の発言の直前へ。1回目で前置きを読ませ、2回目で使い回せるか
        for _ in range(2):
            n += 1
            runs.append(
                (
                    f"{len(runs) + 1}通目 内面メモを最後に置いた(改善案)",
                    ollama_chat(
                        client,
                        base,
                        args.model,
                        build_messages(persona, "tail", n, "おすすめの本を教えて"),
                        args.max_tokens,
                    ),
                )
            )
        loaded = ps(client, base)

    out += [
        "| 送り方 | 最初の字 | 読み込み | 読んだトークン | 読む時間 "
        "| 書いたトークン | 書く時間 | トークン/秒 | 合計 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, r in runs:
        out.append(
            f"| {name} | {r['first_ms']} | {r['load_ms']} | {r['prompt_tokens']} | "
            f"{r['prompt_ms']} | {r['gen_tokens']} | {r['gen_ms']} | {r['tok_per_s']} | "
            f"{r['total_ms']} |"
        )
    out += ["", "## 読み込まれているモデル(ollama ps)", ""]
    for m in loaded:
        size = int(m.get("size") or 0)
        vram = int(m.get("size_vram") or 0)
        gpu = f"{round(vram * 100 / size)}%" if size else "?"
        out.append(
            f"- {m.get('name')}: {size / 1e9:.1f} GB、GPU {gpu}、"
            f"文脈 {m.get('context_length', '?')}、外れる時刻 {m.get('expires_at', '?')}"
        )
    out += [
        "",
        "## 読み方",
        "",
        "- 「読み込み」が大きい行: モデルを読み込み直した。--cold の1通目だけなら正常。"
        "ふだんの会話で起きているなら、keep_alive(既定5分)で外れている",
        "- 「読んだトークン」: 使い回せた分は数えられない。2通目が1通目と同じくらいなら、"
        "毎ターン前置きを全部読み直している",
        "- 3〜4通目で4通目の「読んだトークン」が小さくなれば、内面メモを後ろへ動かすと速くなる",
        "- GPU が 100% 未満: モデルの一部が CPU で動いている。文脈(num_ctx)を下げるか、"
        "小さい量子化にすると全部 GPU に載る",
    ]
    return "\n".join(out)


# ---------------------------------------------------------------------------
# 3) models: 複数のモデルを同じ条件で比べる(ベースモデルの比較)
# ---------------------------------------------------------------------------

# 採用の目安(設計「ベースモデル比較と切り替え 進め方 v0.1」で悠斗が OK した仮の線)。
# 1台目(ふつうは今の eva)の実測を見て直すことがあるので、手入れ帳「モデルを比べる」と揃えて変える
BAR_WARM_FIRST_MS = 2500  # 温まった状態で、最初の字が出るまで(これ以内)
BAR_WARM_FIRST_RATIO = 2.0  # 1台目の何倍まで遅くてよいか
BAR_TOK_PER_S = 10.0  # 1秒に書けるトークン数(これ以上。声の読み上げに追いつくため)
BAR_LOAD_MS = 30_000  # 冷えた状態からの読み込み(これ以内)
BAR_RAM_USED_GB = 28.0  # モデルを読み込んだあとの PC 全体のメモリ使用量(これ以内)

# 温まった状態で送る質問。毎回変えて、同じ答えの使い回しにならないようにする
WARM_QUESTIONS = (
    "おすすめの本を教えて",
    "週末の過ごし方で迷ってる",
    "最近ちょっと寝不足なんだ",
)


def unload_all(client: httpx.Client, base: str) -> None:
    """読み込まれているモデルを全部外す(次に測るモデルが VRAM を独り占めできるように)。

    アプリの埋め込みモデルなども外れるが、次に使うときに読み直されるだけで困らない。
    """
    for m in ps(client, base):
        name = m.get("name") or m.get("model")
        if name:
            client.post(f"{base}/api/generate", json={"model": name, "keep_alive": 0})
    # 外れるまで少し待つ(すぐ次を読み込むと、VRAM がまだ空いていないことがある)
    for _ in range(20):
        if not ps(client, base):
            return
        time.sleep(0.5)


def memory_now() -> dict[str, float] | None:
    """PC 全体のメモリとスワップの使用量(GB)。psutil が無ければ None(表に出さないだけ)。"""
    try:
        import psutil
    except ImportError:
        return None
    vm = psutil.virtual_memory()
    sw = psutil.swap_memory()
    return {"ram_used_gb": vm.used / 1e9, "ram_total_gb": vm.total / 1e9, "swap_gb": sw.used / 1e9}


def placement(entry: dict[str, Any] | None) -> dict[str, float | None]:
    """`ollama ps` の1行から、GPU に載った量と RAM 側の量を出す(GB と割合)。"""
    if not entry:
        return {"size_gb": None, "vram_gb": None, "ram_gb": None, "gpu_pct": None}
    size = int(entry.get("size") or 0)
    vram = int(entry.get("size_vram") or 0)
    return {
        "size_gb": round(size / 1e9, 1),
        "vram_gb": round(vram / 1e9, 1),
        "ram_gb": round((size - vram) / 1e9, 1),
        "gpu_pct": round(vram * 100 / size) if size else None,
    }


def summarize_model(
    model: str,
    cold: dict[str, Any],
    warm: list[dict[str, Any]],
    ps_entry: dict[str, Any] | None,
    mem: dict[str, float] | None,
) -> dict[str, Any]:
    """1モデル分の計測を、表の1行に使う値にまとめる(温まった状態は中央値)。"""

    def med(key: str) -> float | None:
        vals = [r[key] for r in warm if r.get(key) is not None]
        return round(statistics.median(vals), 1) if vals else None

    return {
        "model": model,
        "load_ms": cold.get("load_ms"),
        "cold_first_ms": cold.get("first_ms"),
        "warm_first_ms": med("first_ms"),
        "prompt_ms": med("prompt_ms"),
        "prompt_tokens": med("prompt_tokens"),
        "tok_per_s": med("tok_per_s"),
        **placement(ps_entry),
        "ram_used_gb": round(mem["ram_used_gb"], 1) if mem else None,
        "swap_gb": round(mem["swap_gb"], 1) if mem else None,
    }


def check_bars(row: dict[str, Any], baseline: dict[str, Any] | None) -> dict[str, bool | None]:
    """採用の目安に届いているか。測れなかった項目は None(表では「-」)。

    baseline は1台目(ふつうは今の eva)。「1台目の何倍まで」の比べ方に使う。
    """

    def le(v: float | None, bar: float) -> bool | None:
        return None if v is None else v <= bar

    warm = row.get("warm_first_ms")
    base_warm = (baseline or {}).get("warm_first_ms")
    if warm is None:
        warm_ok = None
    else:
        warm_ok = warm <= BAR_WARM_FIRST_MS
        if base_warm:
            warm_ok = warm_ok and warm <= base_warm * BAR_WARM_FIRST_RATIO
    tps = row.get("tok_per_s")
    return {
        "warm": warm_ok,
        "tps": None if tps is None else tps >= BAR_TOK_PER_S,
        "load": le(row.get("load_ms"), BAR_LOAD_MS),
        "ram": le(row.get("ram_used_gb"), BAR_RAM_USED_GB),
    }


def render_models(rows: list[dict[str, Any]]) -> str:
    """比べた結果を Markdown にする(スレッドや手入れ帳にそのまま貼れる形)。"""

    def cell(v: Any) -> str:
        return "-" if v is None else str(v)

    def mark(v: bool | None) -> str:
        return "-" if v is None else ("○" if v else "×")

    out = [
        "# モデルの比べ(速さとメモリ。時間は ms)",
        "",
        "| モデル | 読み込み | 最初の字(冷) | 最初の字(温) | 読む時間(温) | トークン/秒 "
        "| 大きさ GB | GPU 側 GB | RAM 側 GB | GPU 割合 | PC のメモリ使用 GB | スワップ GB |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        gpu = f"{r['gpu_pct']}%" if r.get("gpu_pct") is not None else "-"
        out.append(
            f"| {r['model']} | {cell(r['load_ms'])} | {cell(r['cold_first_ms'])} | "
            f"{cell(r['warm_first_ms'])} | {cell(r['prompt_ms'])} | {cell(r['tok_per_s'])} | "
            f"{cell(r['size_gb'])} | {cell(r['vram_gb'])} | {cell(r['ram_gb'])} | {gpu} | "
            f"{cell(r['ram_used_gb'])} | {cell(r['swap_gb'])} |"
        )
    baseline = rows[0] if rows else None
    out += [
        "",
        "## 採用の目安",
        "",
        f"最初の字(温)≦{BAR_WARM_FIRST_MS}ms かつ 1台目の{BAR_WARM_FIRST_RATIO:g}倍以内 / "
        f"{BAR_TOK_PER_S:g} トークン/秒以上 / 読み込み≦{BAR_LOAD_MS // 1000}秒 / "
        f"PC のメモリ使用≦{BAR_RAM_USED_GB:g}GB",
        "",
        "| モデル | 最初の字 | 書く速さ | 読み込み | メモリ | 評価セットへ進める |",
        "|---|:-:|:-:|:-:|:-:|:-:|",
    ]
    for r in rows:
        bars = check_bars(r, baseline)
        go = all(v is not False for v in bars.values())
        out.append(
            f"| {r['model']} | {mark(bars['warm'])} | {mark(bars['tps'])} | "
            f"{mark(bars['load'])} | {mark(bars['ram'])} | {'進める' if go else '止める'} |"
        )
    out += [
        "",
        "## 読み方",
        "",
        "- 冷 = ほかのモデルを全部外してからの1通目(読み込みから)。温 = 続けて3通送った中央値",
        "- RAM 側 GB が 0 より大きい: モデルの一部が CPU で動いている(26b はそういう作り)。"
        "書く速さが落ちるのはここ",
        "- スワップが増えていたら、メモリが足りずにディスクを使っている。"
        "ほかのアプリを閉じて測り直す",
        "- 「止める」のモデルは、評価セット(scripts/eval_persona.py)に進めなくてよい",
    ]
    return "\n".join(out)


def system_from_pack(pack_arg: str) -> str:
    """Pack の人格の文を、コアと同じ決め方で作る(file モードなら persona/system.md そのもの)。"""
    from sentinel_core.agent.prompts import build_system
    from sentinel_core.character.pack import load_pack

    # パスならそのまま、そうでなければ入れてある Pack(characters/<id>)を指す(eval_persona と同じ)
    path = Path(pack_arg).expanduser()
    if not (path / "character.yaml").is_file():
        path = Settings.load().characters_dir / pack_arg
    if not (path / "character.yaml").is_file():
        raise SystemExit(f"Pack が見つかりません(character.yaml が無い): {pack_arg}")
    pack = load_pack(path)
    if not pack.valid:
        raise SystemExit(f"Pack が不正です: {pack.error}")
    return build_system(pack, pack.system_fragment)


def models_bench(args: argparse.Namespace) -> str:
    base = args.endpoint.rstrip("/")
    base = base[: -len("/v1")] if base.endswith("/v1") else base
    if args.pack:
        persona = system_from_pack(args.pack)
    elif args.system_file:
        persona = Path(args.system_file).read_text(encoding="utf-8")
    else:
        persona = DEFAULT_PERSONA
    rows: list[dict[str, Any]] = []
    with httpx.Client(timeout=args.timeout) as client:
        for model in args.models:
            print(f"… {model} を測っています", file=sys.stderr)
            unload_all(client, base)  # 前のモデルを外して、同じ条件から始める
            n = 1
            # 今のコアと同じ並び(人格のすぐ後ろに毎ターン変わる内面メモ)で送る
            cold = ollama_chat(
                client, base, model, build_messages(persona, "head", n, "ただいま"), args.max_tokens
            )
            warm = []
            for q in WARM_QUESTIONS:
                n += 1
                warm.append(
                    ollama_chat(
                        client, base, model, build_messages(persona, "head", n, q), args.max_tokens
                    )
                )
            entry = next(
                (m for m in ps(client, base) if (m.get("name") or m.get("model")) == model), None
            )
            if entry is None:
                # 「eva」と「eva:latest」のように名前の書き方が違うときの予備
                entry = next(
                    (m for m in ps(client, base) if str(m.get("name", "")).startswith(model)),
                    None,
                )
            rows.append(summarize_model(model, cold, warm, entry, memory_now()))
    if args.json:
        return json.dumps(rows, ensure_ascii=False, indent=2)
    return render_models(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="チャットの返事の遅さを計測する")
    sub = parser.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("report", help="ふだんの会話で記録された段階ごとの時間を集計する")
    rp.add_argument("--limit", type=int, default=30, help="直近何件を集計するか")
    rp.add_argument("--db", default=None, help="sentinel.db の場所(省略時はアプリの既定の場所)")
    rp.add_argument("--json", action="store_true", help="集計せず、生の記録を JSON で出す")
    op = sub.add_parser("ollama", help="Ollama を直接たたいてモデル側の時間を測る")
    op.add_argument("--model", default="eva")
    op.add_argument("--endpoint", default=None, help="省略時は config の llm.endpoint")
    op.add_argument("--system-file", default=None, help="人格の文(system.md)。省略時は仮の文")
    op.add_argument("--cold", action="store_true", help="最初にモデルを外して、読み込みから測る")
    op.add_argument("--max-tokens", type=int, default=120, help="1回に書かせる最大トークン数")
    op.add_argument("--timeout", type=float, default=180)
    mp = sub.add_parser("models", help="複数のモデルを同じ条件で比べる(ベースモデルの比較)")
    mp.add_argument("models", nargs="+", help="比べるモデル(1台目を基準にする。例: eva eva-26b)")
    mp.add_argument("--pack", default=None, help="この Pack の人格の文を使う(例: eva)")
    mp.add_argument("--system-file", default=None, help="人格の文のファイル(--pack が無いとき)")
    mp.add_argument("--endpoint", default=None, help="省略時は config の llm.endpoint")
    mp.add_argument("--max-tokens", type=int, default=120, help="1回に書かせる最大トークン数")
    mp.add_argument(
        "--timeout", type=float, default=300, help="1回の待ち(大きいモデルの読み込み用に長め)"
    )
    mp.add_argument("--json", action="store_true", help="表ではなく JSON で出す(結果を残す用)")
    args = parser.parse_args()

    # Windows のコンソールでも日本語の表が崩れないように UTF-8 で出す
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    if args.cmd == "report":
        db = Path(args.db) if args.db else Settings.load().db_path
        turns = load_turns(db, args.limit)
        if args.json:
            print(json.dumps(turns, ensure_ascii=False, indent=2))
        else:
            print(report(turns))
    else:
        if args.endpoint is None:
            args.endpoint = Settings.load().data["llm"]["endpoint"]
        print(models_bench(args) if args.cmd == "models" else ollama_bench(args))


if __name__ == "__main__":
    main()
