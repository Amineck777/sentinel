# 41 「返事が遅い」を直す前に、段階ごとの時間を測る

## 一言で
チャットの返事が遅いと感じたとき、勘で直さず、まず1ターンを段階ごとに数字で残す仕組みを入れた。
体感の遅さは「全体の時間」ではなく**最初の字(と最初の声)が出るまでの時間**でほぼ決まる。だからそこを分解して見る。

## 背景
- 「直す前に測る」と決めたのは利用者(悠斗)。原因の候補が複数あり、勘で直すと外すため。
  1. Ollama の既定の keep_alive(話さないと **5分** でモデルをメモリから外す。次の1通目は読み込みから始まる)
  2. 8GB VRAM で num_ctx 8192 だと、モデルの一部が CPU に落ちる
  3. 内面メモが system の前の方(人格の直後)に、毎ターン違う文で入る。
     Ollama は前回と同じ前置きの読み取り結果(**KV キャッシュ**)を使い回すが、前の方が毎回変わると使い回せない
  4. 埋め込み検索(記憶の思い出し)
  5. 声の合成が1文目の「。」を待つこと
- 用語
  - **TTFT**(Time To First Token): 送ってから最初の字が出るまで。体感の主役
  - **prompt eval**: LLM が送られた文を読む処理。長い・毎回変わるほど長い
  - **KV キャッシュ**: 読んだ結果の使い回し。前置きが前回と同じ部分にだけ効く

## しくみ
時間の表し方を2種類に分けた(`core/sentinel_core/turn_timing.py` の `TurnTimer`)。

- **marks**: ターン開始から**何 ms 後**にその出来事が起きたか(`mark()`。最初の1回だけ記録)
- **spans**: その段階に**何 ms かかった**か(`span()` / `add_span()`。同名は合計)

分けた理由: 声の合成は LLM の生成と**並んで走る**ので、所要(spans)を足してもターン全体の時間にならない。
「いつ」は marks、「どれだけ」は spans で持つ。

流れ(`core/sentinel_core/agent/service.py` の `_generate_turn`):

```
開始 → probe(モデルの状態を聞く) → search → history → recall → affect
     → mark prompt(送る文ができた)
     → mark llm_first(LLM が最初の字) → mark first_token(画面へ最初の字)
     → mark llm_done → save → mark total
声:  tts_first / tts_total(span)、first_audio / audio_done(mark)
```

- `summary_line` が1行にして、コアのログに「返事の時間: …」と出す。`LABELS` が日本語名と並び順。
  `llm_first` の後ろの「待ち」は `llm_first − prompt` = LLM そのものの待ち
- 保存先は `turn_logs.timings`(`core/sentinel_core/db/migrations.py` の版21)。`db/store.py` の
  `set_turn_timings` で書き、`recent_timings` で読む

**モデルの状態は /api/ps で聞く。** OpenAI 互換の口(/v1/chat/completions)は `load_duration` や
`prompt_eval_duration` を返さない。そこで分担した。
- コア: 送る前に `core/sentinel_core/llm/openai_compat.py` の `model_status` が Ollama の `/api/ps` を
  **0.5 秒上限**で聞き、「読み込み済みか・GPU 何%か(・context_length)」だけ残す。失敗したら None で会話は止めない。
  `_with_tag` で `eva` と `eva:latest` を同じ名前にそろえる
- `scripts/bench_chat.py ollama`: Ollama 本来の `/api/chat` で細かい内訳(読み込み・prompt eval・速度)を測る

**声は文字より遅れて終わる。** 観測ログを書く時点では声の時間がまだ無い。
`core/sentinel_core/tts/service.py` の `Utterance.when_done` に「終わったら書き直す」関数
(`_save_voice_timings`)を渡し、音声の作業タスクが `mark_finished` を呼んだときに実行する。
すでに終わっていたら `when_done` がすぐ呼ぶ(競合の対策)。

画面側は `app/src/features/chat/useChat.ts` が、開発版だけ送信からの時間をコンソールに `[返事の時間]` で出す
(コアから見えない「届いてから描かれるまで」用)。

## やってみる
手順の正は `MAINTENANCE.md` の「返事の速さ」節。要点だけ。

```
core\.venv\Scripts\python.exe scripts\dev.py
core\.venv\Scripts\python.exe scripts\bench_chat.py report
core\.venv\Scripts\python.exe scripts\bench_chat.py report --limit 50 --json
core\.venv\Scripts\python.exe scripts\bench_chat.py ollama --model eva --cold
```

- 声をオンで10回ほど話す。1回は5分以上あけて(モデルが外れた後の遅さ)、1回は検索つきで
- `ollama` の表は、内面メモを今の位置(head)と最後の発言の直前(tail)に置いた場合を比べる。
  tail で「読んだトークン」が大きく減れば、並べ替えで待ちが縮む見込み
- 読み方: 「LLM最初の字(待ち)」が大きいとき → `モデル未読み込み` か `GPU 100%未満` か、どちらでもなければ送る文を読む時間
- テストは `core/tests/test_turn_timing.py`

## ハマりどころ
- **int() で切り捨てたらテストが落ちた。** 0.05 秒 ×2 が 98ms になった(浮動小数の誤差で 0.0999… 秒)。
  `TurnTimer` では `round()` にした。時間の ms 変換は切り捨てず四捨五入
- **クラウドで本物の Ollama を試せなかった。** ollama.com のダウンロードがプロキシで拒否された。
  そこで偽の Ollama(`http.server` で `/api/chat`・`/api/ps`・`/v1/chat/completions`)を立てて動作だけ確認した。
  最初の偽物は `/v1/chat/completions` を実装しておらず、**Content-Length なしの空応答**で httpx が
  応答の終わりを待ち続けて固まった。偽物のサーバーでも、応答には長さを付ける
- **未確認:** KV キャッシュが実際にどれだけ効くか。特に gemma 系のスライディングウィンドウ注意で
  使い回しが効くかは分からない。Windows 実機の `bench_chat.py ollama` で確かめる。
  それまで「内面メモが原因」は仮説のまま

## 確認問題
1. marks と spans を分けたのはなぜか。(ヒント: 声の合成)
2. コアが `/api/ps` を 0.5 秒上限で聞くのはなぜで、そこからは何が分かり、何は分からないか。
3. 観測ログを書いた時点で声の時間が無いとき、どう書き足すか。すでに終わっていたらどうなるか。
4. 「体感の遅さ」を見るとき、全体の時間より何を分解して見るべきか。
5. `int()` を `round()` に変えた理由は。
