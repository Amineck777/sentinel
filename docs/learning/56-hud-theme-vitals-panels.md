# 56 HUD テーマ:声のアイコン・声の輪・PC の様子・浮かぶパネル

## 一言で
アプリ全体を起動画面と同じ「暗い地に光る細い線」にそろえた(ADR 0128、PR #114〜#117 と作業中の PR4)。
決め手は **テーマを部品に持たせず `<html data-theme="hud">` と CSS 変数の上書きだけにしたこと**と、
**「何を毎フレーム動かすか・隠れたら止まるか」を最初に決めたこと**。GPU 8GB を LLM と分け合う PC で、見た目が重さにならないようにするため。

注意: 作業中の PR4(浮かぶパネル)は未マージ。Windows 実機での見た目の確認は未確認(ブラウザ開発と自動テストの範囲)。

## 背景
- 要望は JARVIS 風の UI。起動画面(ノート 54)のリングの見た目をアプリ全体に広げたい
- RTX 4060 Ti 8GB は LLM が使う。three.js の後処理(ブルーム)のような派手な光は GPU を取り合うので選ばない
- 部品ごとに HUD 版を作ると部品が倍になり、直すたびに 2 か所を触る

## しくみ

### 1. テーマ土台(PR #114)
- `app/src/theme/theme.ts` が `<html>` に `data-theme` / `data-hud-color` / `data-hud-motion` を付ける。`app/src/theme/hud.css` は、その時だけ CSS 変数(地・線・強調色)を上書きする
- 部品は変数を読むだけでテーマを知らない。切り替えは即座に効く
- 色の正は `tokens.css`(いつもの)と `hud.css`(HUD)。設定の既定値は Rust の `settings.rs` が正(ノート 27)
- 軽さの約束:
  - 動かすのは transform・opacity・SVG の属性だけ
  - ぼかしは使わない
  - 光は `box-shadow` 1 本まで
  - 隠れた窓では止める
  - Windows のアニメーション効果オフでは止める

### 2. 左上の声のアイコン(PR #114)
- `app/src/features/chat/VoiceCore.tsx`(計算は `voiceCoreMath.ts`)。話している間は声の音量、聞いている間はマイク、考え中は外の弧が回る
- 毎フレーム React の state を更新すると、1 秒 30 回チャット窓全体を調べ直す。そこで `requestAnimationFrame` から SVG の `line` の `x2/y2` を**直接書き換える**。React は最初に棒を置くだけ
- 音量は `app/src/features/voice/voicePlayer.ts` の `AnalyserNode`(Web Audio が音を分析して波形をくれる部品)から `level()` で取る。値は RMS(二乗平均の平方根=音の大きさの目安)×4

### 3. アバター窓の吹き出しと足元の輪(PR #115)
- 吹き出しとメニューは暗い半透明の板(`avatarHud.css`)
- 足元の声の輪は `app/src/features/avatar/scene/voiceRing.ts`。輪と弧と棒 48 本。棒は `InstancedMesh`(同じ形を 1 回の描画命令でまとめて描く)1 つなので、描く回数は増やさない
- 輪の濃さ `RING_MAX_OPACITY` は、クリック透過の判定 `HIT_ALPHA`(画素の不透明度 120/255 ≒ 0.47)より**下**に保つ(ノート 43 と同じ罠)。濃いと「体の上」と判定され、輪の上のクリックが下のアプリに通らなくなる

### 4. PC の様子のリング(PR #116)
```
コア vitals.py ──(1秒に1回だけ作り直す)──▶ GET /v1/system/vitals
   CPU : psutil.cpu_percent(interval=None)
   GPU : nvidia-ml-py (pynvml)
   モデルの GPU 載り : Ollama /api/ps の size_vram / size
   返事の速さ : 観測ログ(turn_logs.timings)の中央値
画面 useVitals.ts ──答えが返ってから次を予約──▶ VitalsRings.tsx(計算は vitalsMath.ts)
```
- CPU は「前回呼んでからの平均」を返すので待たない。ただ最初の 1 回は意味の無い 0。だから起動時に 1 回空打ちしておく
- 返事の速さ(t/s)は**平均でなく中央値**。モデルの読み込み直しの遅い 1 回に引っぱられない
- 何人が聞きに来ても、コアは `min_interval_sec`(1 秒)に 1 回しか作り直さない
- 画面側は `setInterval` ではなく「答えが返ってから次を予約」。コアが遅い時に問い合わせが積み重ならない。`document.hidden`(窓が隠れている)間は止める
- 8 割以上で琥珀、モデルが CPU にはみ出したら VRAM のリングを赤

### 5. 浮かぶパネル(PR4、作業中)
- 「一度に 1 枚」の決まりは React から切り離した純粋なクラス `PanelBoard`(`app/src/features/panels/panelBoard.ts`)に置く。時刻は引数で渡すので、待たずにテストできる(ノート 54 の `decide` と同じ考え方)
- 調べもの・道具の結果は新しいものが置きかえ、`SHOW_MS` の間だけ出る。タイマーは出来事が無い間だけ
- コアは WS に `tool_result` を足す(`core/sentinel_core/agent/tool_step.py` の `result_event`)。送るのは道具の決まった文(`render_summary`)とうまくいったかだけ。ファイルの本文など中身は送らない
- 描くのは `app/src/features/avatar/FloatingPanel.tsx`。歯車の「アバターの横に浮かぶパネルを出す」(avatarPanels)でオフにできる

## やってみる
コアを開発起動した状態(ノート 50)で、Windows PowerShell から 1 行ずつ。

```powershell
curl.exe -H "X-Sentinel-Token: dev-token" http://127.0.0.1:8765/v1/system/vitals
```
cpu・ram・gpu・vram と、モデルの載り・返事の速さが JSON で返る。GPU が無い PC では `gpu` と `vram` が null になり、`gpu_note` に理由(`no_gpu` など)が入る(GPU の無い開発環境で確かめた)。

```powershell
cd app; npm run dev
```
ブラウザで次を開いて見比べる(アドレスの値が設定より優先される。`theme.ts`)。
- `http://localhost:5173/?theme=classic` いつもの白い紙
- `http://localhost:5173/?theme=hud&hudColor=amber` 琥珀色の HUD
- `http://localhost:5173/?hudMotion=off` 動きを止める

テスト:
```powershell
cd app; npm test
```

## ハマりどころ
1. **ファイル名の大文字小文字(TS1261)**
   `VoiceCore.tsx` と `voiceCore.ts`(計算)を並べたら、CI の tauri(Windows)で TS1261 になった。Windows は大文字小文字を区別せず、同じファイルを 2 通りの名前で読んだと見なされる。計算側を `voiceCoreMath.ts` に改名して解決。大文字小文字だけが違う名前は作らない。
2. **ホバーで文字が消える(#116 と #117)**
   白い紙用の `--accent-soft`(ほぼ白)が HUD の暗い板でもホバー色に使われ、白い文字が読めなくなった。HUD の板のときだけ `color-mix(in srgb, var(--accent) 22%, transparent)` に差し替えた。変数 1 つの意味が「白い紙の上の薄い色」に固定されていたのが原因。暗い地では別の値が要る。
3. **メニューで 2 つ選ばれて見える**
   開いた時に最初の項目へ `focus()` したまま、マウスの下の項目もホバーで塗られた。`ContextMenu.tsx` の `onPointerMove` で、マウスを乗せた項目へ focus も移して解決(ホバーと focus を 1 つにそろえる)。
4. **「記憶」が縦 1 文字ずつ**
   上の帯が混むと、flex の子(「記憶」ボタン)が縮んで日本語が縦に割れた。ボタンに `flex: none` と `white-space: nowrap`、帯(`StatusRail.tsx`)は `flex-wrap` にして、右のまとまり `.rail__right` ごと次の行へ送る。
5. **クリックが通らない(予防)**
   声の輪を濃くすると透過判定に引っかかる。濃さの上限は `HIT_ALPHA` より下。

## 確認問題
1. テーマを部品ごとに作らず `data-theme` と CSS 変数にした理由は?
2. 声のアイコンの棒を React の state で描かず、`x2/y2` を直接書き換える理由は?
3. 返事の速さに平均でなく中央値を使うのはなぜ? CPU の最初の 1 回を空打ちするのはなぜ?
4. 画面が `setInterval` でなく「答えが返ってから次を予約」にする利点は?
5. 足元の輪の濃さを `HIT_ALPHA` より下にするのはなぜ?
