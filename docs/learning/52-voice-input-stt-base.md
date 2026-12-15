# 52 音声入力 PR1:土台と計測(STT。ADR 0125)

## 一言で
マイクの声を文字にする **STT** の土台を作った。エンジンは TTS と同じ「差し込み口(Protocol)+ factory」の形なので、将来エンジンを替えても会話の側は変わらない。
どのモデルを使うかは評判ではなく、**自分の声で測った数字(CER と1文の秒数)** で決める。そのための計測の道具(`scripts/bench_stt.py`)まで PR1 に入れた。

## 背景
- ここまでは文字を打つだけ。声で話しかけたい
- 動かす PC は VRAM 8GB。会話の LLM(gemma4:e4b)がほぼ使い切っている
- 「2026年の比較で良いらしい」だけでは決められない。自分の声・自分のマイク・自分の PC で測る必要がある
- PR1 は「聞き取れる」と「測れる」まで。マイクを開いて聞き続ける流れは PR2

## しくみ

### 用語
- **STT**: Speech To Text。声 → 文字(TTS の逆)
- **VAD**: Voice Activity Detection。音の中の「人が話している部分」を見つける。**Silero VAD** は 0.6MB の小さなモデル
- **CER**: Character Error Rate。文字の誤り率。0 が完璧
- **RTF**: Real Time Factor。処理時間 ÷ 音声の長さ。0.25 なら 5 秒の声を約 1.2 秒で文字にできる(小さいほど速い)
- **sherpa-onnx**: 音声認識・VAD などを1つの書き方で動かせるライブラリ。中の計算は **ONNX Runtime**(ONNX 形式のモデルを動かすエンジン)
- **hotwords**: 出てきやすい言葉(「エヴァ」など)をエンジンへ渡すヒント

### 全体の流れ
```
WAV(16bit・モノラル) ─→ read_wav ─→ Audio(pcm のバイト列 + 周波数)
                                        │ (計測・録音のとき) SileroVad.speech_only で前後の無音を落とす
                                        ▼
                         STTEngine.transcribe ─→ Transcript(生の文字・秒数)
                                        ▼
                         clean_transcript(整える。捨てるなら None)
                                        ▼
                                  チャットへ(PR2 以降)
```

### 1. 差し込み口(`core/sentinel_core/stt/base.py`, `factory.py`)
- `STTEngine` は Protocol(「この形の関数を持っていればよい」という約束。継承は要らない)。`tts/base.py` と同じ作り
- `make_stt_engine` が config の `stt:` から作る。`engine: none` や知らないモデル名なら `None` を返し、音声入力なしで動く
- 新エンジン(faster-whisper など)は、同じ形のクラスを書いて factory に1行足すだけ
- モデルの読み込みは起動時でなく**最初に聞き取るとき**(遅延初期化。起動を遅くしない)。`unload` で RAM に返せる

### 2. 音声は numpy に頼らない(`stt/audio.py`)
- やり取りは「16bit モノラル PCM のバイト列 + サンプリング周波数」の `Audio` だけ
- sherpa-onnx・numpy・sounddevice は任意の依存(`pyproject` の `[stt]`)で CI には入れない。だから API とテストは標準ライブラリだけで動く。numpy を使うのは、本当にモデルへ渡す `sherpa_engine.py` と `vad.py` の中だけ
- `read_wav` は 8/16/24/32bit やステレオも受けて 16bit モノラルに直す

### 3. エンジン(`stt/sherpa_engine.py`, `models.py`)
- `models.py` のモデル表(`MODELS`)が正。入手先・ファイル名・種類(kind)を持ち、`scripts/setup_stt.py` も `sherpa_engine.py` も同じ表を見る。sherpa-onnx が対応する種類ならモデル追加は表に1つ足すだけ
- `_build` が kind(qwen3_asr / sense_voice / whisper)ごとに `OfflineRecognizer` を作る。hotwords が効くのは Qwen3-ASR だけ
- 重い処理(読み込み・聞き取り)は `asyncio.to_thread` で別スレッドへ。会話の流れ(イベントループ)を止めない(ノート 21 と同じ話)
- `asyncio.Lock` で同時に1つだけ。`Transcript` は聞き取り時間(`elapsed_ms`)と読み込み時間(`load_ms`)を分けて持つ。「読み込み」を混ぜると速さの比較が狂うため

### 4. 聞き取りの整え方(`stt/textfix.py`)
順番は ①前後の空白を取る ②言い直し辞書(長い言葉から先に置換)③捨てるものを判定。
- 捨てる: 空・記号だけ / つなぎ言葉だけ(「えー」「あの」…)/ Whisper 系が無音で出しがちな幻聴(「ご視聴ありがとうございました」)。捨てるときは `None`
- 「うん」「はい」は返事として意味があるので捨てない
- 言い直し辞書の直し先は hotwords にも使う(`hotwords_from`)。同じ設定を2か所で効かせる

### 5. CER(`stt/cer.py`)
- 日本語は単語の区切りがないので文字で数える。レーベンシュタイン距離(置換・抜け・余分を各1)÷ 正解の文字数
- 比べる前に `normalize`(全角英数を半角に・小文字・句読点と空白を除く)。エンジンごとに句読点の付け方が違うだけで点が変わるのを避ける
- `total_cer` は誤り合計 ÷ 文字数合計。1文ごとの平均だと短い文に引っぱられる

### 6. API(`core/sentinel_core/api/http/stt.py`)
- `GET /v1/stt`: エンジン・モデル・入っているか・読み込み済みか
- `POST /v1/stt/transcribe`: 本文に WAV をそのまま。`raw_text`(生)と `text`(整えた後。捨てるなら null)と秒数を返す。8MB 超は 413、エンジン無しは 503

### 7. なぜ CPU か・なぜ sherpa-onnx か
- **CPU にした理由**: VRAM 8GB は e4b がほぼ使い切る。faster-whisper の large-v3-turbo int8 でも VRAM を約 1.5GB 取り、Ollama が層を CPU にこぼすと**返事が遅くなる**。聞き取りは話し終わった直後の一瞬だけで、その後に LLM が動くので、CPU の取り合いも起きにくい
- **sherpa-onnx にした理由**: Windows に pip だけで入り、CUDA の DLL 合わせが要らない。Qwen3-ASR・SenseVoice・Whisper と Silero VAD を同じ書き方で使える
- 2026年の日本語比較(20本の小さな比較)では Qwen3-ASR 1.7B が CER 0.14 で最良、Whisper turbo 0.184。ただし規模が小さく、本人の声ではない。だから測る道具を作った

### 8. 測ってみた(クラウドの CPU 4つ、見本の5秒の文)
| モデル | 時間 | RTF | RAM 増 | 備考 |
|---|---|---|---|---|
| qwen3-asr-0.6b | 1.1 秒 | 0.25 | +1.4GB | 既定 |
| whisper-turbo | 1.5 秒 | 0.35 | +1.9GB | |
| sense-voice | 0.1 秒 | 0.03 | +0.4GB | 速いが正確さは落ちる |

Windows の i5-14400F での結果は**未確認**(まだ測っていない)。ここの数字は目安で、本番の判断は手元の `bench_stt.py` の結果で行う。

## やってみる
リポジトリ直下で、PowerShell に1行ずつ。
```powershell
core\.venv\Scripts\python.exe scripts\setup_stt.py --all
core\.venv\Scripts\python.exe scripts\bench_stt.py record
core\.venv\Scripts\python.exe scripts\bench_stt.py run --detail
```
- 1行目: 依存([stt])と、手で置く 1.7B 以外のモデル・VAD を入れて、試しに聞き取らせる
- 2行目: 読み上げる文が1つずつ出る。Enter で録音開始、もう一度 Enter で止める。録音は `{APP_DATA}/sentinel/stt/bench/` に置かれ git に入らない。言い間違えたら同じ場所の `refs.tsv` を直す
- 3行目: 入っているモデル全部で CER と1文の秒数を表にする。`--detail` で1文ずつの結果も出る。アプリと Ollama の e4b を起動したままだと、ふだんの速さに近い

## ハマりどころ
1. **SenseVoice が日本語を中国語にした**
   - 2025-09-09 版は `language="ja"` を渡しても広東語(`<|yue|>`)と判定し、「発群运动神经持合要求答」のような中国語が出た
   - 対処: 2024-07-17 版にしたら正しく日本語になった(`models.py` の dir 名とコメント)。「新しい版ほど良い」とは限らない
2. **Whisper turbo の文の後ろが切れた**(「…どんな要求にも応」)
   - sherpa-onnx の警告 `decode stopped at the token limit (max_tokens_per_second=6)` が手がかり
   - 原因: 音声1秒あたり 6 トークンまでの上限。日本語は1文字1トークン前後で足りない
   - 対処: `stream.set_option("max_tokens_per_second", "25")`(`_decode`、whisper のときだけ)
3. **長音「ー」を記号扱いで消したら、返事の「うん」まで捨てた**
   - つなぎ言葉の判定で「ー」を記号として除くと、「うーん」と「うん」が同じ「うん」になる。つなぎ言葉の一覧に「うーん」はあるので、「うん」という返事も捨てられた。テストで気づいた
   - 対処: 「ー」は残す。伸ばしすぎ(「ーー」)だけ1つにそろえる(`textfix._core`)
   - 教訓: 記号を消す正規表現は、意味を持つ文字を巻き込みやすい

## 確認問題
1. VRAM 8GB の PC で、STT を GPU でなく CPU にした理由を2つ挙げよ。
2. STT エンジンを faster-whisper に替えるとき、会話の側のコードを変えずに済むのはなぜか。足すものは何か。
3. 音声のやり取りを numpy でなく「バイト列 + 周波数」にした理由は何か。
4. Whisper の文の後ろが切れる原因と、手がかりになった警告、対処を述べよ。
5. 「ー」を記号扱いで消すと、なぜ返事の「うん」が捨てられたか。
