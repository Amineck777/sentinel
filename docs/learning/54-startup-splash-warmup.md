# 54 起動画面とエヴァの先読み(ウォームアップ)

## 一言で
アプリを開いてからコアにつながるまでのラグを、黒い起動画面(回るリング+中央に E.V.A.)で埋める。
その待ち時間に、LLM のモデルを GPU に読み込む「先読み」を裏でやっておく。
覚えておくこと2つ: **先読みは会話と全く同じ指定で送らないと逆効果**、**見せ方の決まりは純粋な関数 `decide` に寄せるとテストが書ける**。

注意: Windows 実機ではまだ確かめていない。確かめたのは、ブラウザ(vite の `splash.html`)+本物のコア(Ollama なし)で「コアを起動しています → Ollama が見つかりません → このまま開きます」の流れ、と自動テスト(core pytest 640 / Vitest 233 / cargo test 22 / clippy)まで。設計は ADR 0127(`docs/adr/0127-startup-splash-and-warmup.md`)。

## 背景
- 起動してからコアにつながるまで数秒〜、LLM は最初の返事のときに初めて GPU へ読み込まれて、そこでまた数秒待たされていた
- 何も出ない時間があると壊れたように見える。待つなら「待っている」と見せたい
- 待ち時間を使えば、最初の返事を速くできる(声と音声認識はすでに先読みしていた。残りが LLM)

## しくみ

```
Tauri(シェル)           コア(Python)
  起動画面を出す ─────▶ lifespan: DB を開く → memory 済み
  0.3秒ごとに聞く ────▶ GET /v1/system/startup
                         └ StartupService が裏(create_task)でエヴァを起こす
                              ├ LLM: 人格の文 + 1文字(GPU)
                              └ 声 : VOICEVOX CORE を読む(CPU)   ← 同時
  decide(答え, 経過時間) → waiting / finishing / failed
  済み or 上限 → splash_done → アバターの窓を出す
```

### コア側(PR1、935f737)
- `core/sentinel_core/startup.py`: 段階は core / memory / eva の3つ。状態は waiting / running / ok / skipped / failed。skipped と failed も「もう待たなくてよい」(開くのを止めない)
- `StartupService._wake_eva`: LLM と声を `create_task` で同時に走らせる。声は CPU、LLM は GPU なので取り合わない
- 段階の結果は **LLM だけで決める**。声が失敗しても会話はできるので止めない。Ollama が見つからなければ skipped
- 先読みの実体: `llm/openai_compat.py` の `warm_up`、`agent/service.py` の `ChatService.warm_up`、`tts/service.py` と `tts/voicevox_core_engine.py` の `warm_up`
- 窓口: `api/http/system.py` の `GET /v1/system/startup`(状態)と `GET/PATCH /v1/system/startup/settings`(先読みのオン/オフ)。配線は `api/app.py` の `_wire_startup` と lifespan
- 待ち方の秒数(先に開く20秒・自動で開く40秒・最短1.2秒)は config の startup 節。画面は毎回コアの答え(`timing`)から読む=値は1か所

### 先読みの中身(いちばん大事)
- 送るのは「人格の文 + 1文字だけ生成(max_tokens=1)」。会話と同じ `/chat/completions` に、**同じ指定で**送る
- `num_ctx` などモデルの指定を変えると、Ollama は別の設定と見なして**モデルを読み込み直す**。先読みが無駄になるので、あえて何も足さない。`keep_alive` も会話に合わせて送らない(送ると外れる時刻だけが会話と食い違う)
- Ollama は直前の文の頭(prefix)の KV キャッシュを再利用する。だから人格の文の計算も最初の返事で省ける
- 記憶・内面メモは返事ごとに変わる=キャッシュに効かないので送らない

### 先読みは起動を止めない
- lifespan の中で待つと、コアの handshake が遅れ、起動画面そのものが遅くなる(本末転倒)。だから `create_task` で裏に回す
- 閉じるときは先読みを cancel。声のタスクも `finally` で一緒に止める(置き去り防止)
- 評価セットの core モードは1ケースごとにコアを起こすので、先読みはオフ(`evals/core_mode.py`)

### シェル側(PR2、aea9f86)
- `app/src-tauri/src/splash.rs`: `begin` / `splash_done` / `splash_retry` / `core_log_tail` / `splash_quit`。アバターを出したかは `REVEALED`(AtomicBool)で持つ。Esc と自動で `splash_done` が2回呼ばれても、`swap` で1回だけ出す
- `main.rs` の CloseRequested: 起動画面を Alt+F4 で閉じると、ほかの窓と同じ「隠す」処理になり、アバターが出ないまま残る罠があった。splash の窓だけ `splash_done` と同じ扱いにした
- `sidecar.rs` の `log_tail`: 配布版のコアはログをファイルに書かず、`windows_subsystem="windows"` で stderr もどこにも出ない。設計書の「ログの場所を開く」は成り立たないので、シェルがコアの stderr の最後の40行を `VecDeque` に覚え、失敗時の「詳しく見る」で出す形に変えた
- 枠なしの窓は角を丸められない → 窓を透明にして、角丸の黒い板(`.splash`)を描く
- リングは three.js でなく SVG + CSS(`Rings.tsx`、`splash.css`)。軽くすぐ出すため。`prefers-reduced-motion`(Windows のアニメーション効果オフ)では回さない

### 画面側: 決まりは純粋な関数へ
- `app/src/features/splash/splashFlow.ts` の `decide`: 入力は「最後のコアの答え・経過時間・全段階が済んでからの時間・コアが起きないと見なす時間」。出力は phase(waiting / finishing / failed)・印・文言・進み具合・「先に開く」を出すか
- React も時計も知らない=時間は引数で渡す。だから「20秒でボタンが出る」「40秒で自動で開く」を、待たずにテストで書ける
- `SplashApp.tsx` は聞いて `decide` に渡して描くだけ
- コアが起きないと見なす秒数(配布版30秒・開発中90秒)だけは、コアにつながる前に要るので画面側の定数
- 設定は2か所: 「起動画面を出す」はシェルの設定なので歯車の「見た目」(`LookTab.tsx`)、「起動時に〇〇を先に起こす」はコアの設定なので「〇〇の行動」(`StartupSection.tsx`)

## やってみる
自動テスト(Windows PowerShell。Windows 実機での起動画面の確認はまだ):

```powershell
cd core; .\.venv\Scripts\python -m pytest tests -q
cd ..\app; npm test
cd src-tauri; cargo test
```

見た目はブラウザで: コアを起動した状態で `cd app; npm run dev` を実行し、`http://localhost:5173/splash.html` を開く。Ollama を止めておくと「Ollama が見つかりません → このまま開きます」になる。

## ハマりどころ
- **先読みが効かない**: 会話と違うモデルの指定(`num_ctx` など)で送るとモデルが読み込み直される。何も足さないのが正解
- **Alt+F4 でアバターが出ない**: 上の CloseRequested の罠。splash だけ別扱いにした
- **ESLint `react-hooks/refs`**: 「描画中に ref を読むな」。`startedAt` / `doneAt` を `useRef` にしていたのを `useState` に変えた
- **ログの場所を開けない**: 配布版は stderr もない。メモリ上の40行に変更
- **先読みを lifespan で待つと逆に遅い**: handshake が遅れる。裏で走らせる

## 確認問題
1. 先読みの要求に `num_ctx` を足してはいけないのはなぜか
2. eva 段階の結果を LLM だけで決め、声の失敗では止めないのはなぜか
3. 先読みを lifespan の中で待たず `create_task` にするのはなぜか。閉じるときは何をするか
4. `splash_done` が2回呼ばれても、アバターが1回だけ出るのはなぜか
5. `decide` を純粋な関数にすると、何が楽になるか
