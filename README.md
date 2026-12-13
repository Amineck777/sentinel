# SENTINEL

デスクトップに常駐する、ローカル LLM のパーソナルアシスタント。主人格(エヴァ)と会話し、記憶し、気持ちを持ち、声とアバターで応える。
仕様書 v3.0 から始まり、今の方針は統合ロードマップと ADR(`docs/adr/`)が正。

あとで調整・見直すこと(記憶の検索のしきい値など)は [MAINTENANCE.md](MAINTENANCE.md)(手入れ帳)に、
まだ作っていない将来の拡張案は機能ごとに [FUTURE_IDEAS.md](FUTURE_IDEAS.md) にまとめている。

## 何が動くか

- **会話:** ストリーミングチャット(FastAPI + WS + Ollama/OpenAI 互換)。Ollama が止まっていても画面は動く(警告の通知を出す)
- **人格:** Character Pack の読み込み・切替。主人格は Ollama のモデル(例: `eva`)に持たせる(ADR 0111・0112)
- **記憶:** 会話の区切りで「出来事」と「マスターの事実」を作り、キーワードと意味の検索で思い出す(ADR 0116)。
  記憶のグラフ(人・もの・関係・推測・整理係の提案・話題・時間)と、一覧・編集・元に戻すための**記憶の窓**(ADR 0117)
- **疑似感情:** 疑似ホルモンと脳波モードの体の層、1件ずつの気持ち、信頼と親しさの関係性。返事の口調・表情・声に出る(ADR 0118)
- **声:** VOICEVOX CORE を同梱して読み上げ、口パクを合わせる(ADR 0113・0115)
- **アバター:** 透明な別窓に VRM を常駐させる。状態(待機・考え中・話す・居眠り)、表情、吹き出し、衣装の切替(ADR 0109・0114)
- **デスクトップ:** トレイ常駐、ホットキー(既定 Alt+Space。使えなければ Ctrl+Shift+Space → Ctrl+Alt+Space。`SENTINEL_HOTKEY` で変更可)、
  配布ビルドでは sidecar(コアの単体実行ファイル)を自動起動

## クイックスタート(S1: 開発モード)

前提: Python 3.11+ / Node 20+(npm)。(Tauri確認には Rust toolchain も)CI は Python 3.11・3.13 / Node 22(手元の版)で確かめている。

```bash
make setup        # 依存インストール
make core-dev     # ターミナル1: コア起動(8765/dev-token)
make ui-dev       # ターミナル2: ブラウザで http://localhost:5173
# Ollama を使う場合: ollama serve。モデルは config.yaml の llm.chat_model か Pack の llm.model
```

Character Pack は `{APP_DATA}/sentinel/characters/` にPackフォルダを置くと
UI右上のセレクタに現れる(リポジトリ直下の `character_pack_template/` をコピーして使える)。

## 主人格(Ollama のモデル)と話す

人格を Ollama の Modelfile に持つモデル(例: `eva`)は、Pack の `character.yaml` に
`llm.model: eva` と `llm.system_prompt: model` を書くとチャットで選べる。
SENTINEL は system を送らないので、Modelfile の人格がそのまま使われる。思考は切ってある(`llm.think: false`)。
私的な Pack はリポジトリの外に置き、次でコアが読む場所へ入れる(リポジトリ直下で):

```powershell
core\.venv\Scripts\python.exe scripts\install_pack.py <Packフォルダ>
```

会話は `sentinel.db` の messages に、返答を作ったモデル名と一緒に残る。詳しくは `docs/learning/05-connect-main-persona.md`。

## デスクトップアプリとして確認・配布(S2)

```bash
make tauri-dev    # 開発ウィンドウ(devモードのコアに接続)
make bundle       # sidecar化 + インストーラ生成(要: pip install pyinstaller)
```

詳細は `docs/implementation-policy.md`(実装方針)を参照。

## Windows(PowerShell)での起動

`make` が無い Windows では、次をリポジトリ直下から実行する。

**初回だけ:**
```powershell
cd core; py -3.13 -m venv .venv; .\.venv\Scripts\Activate.ps1; pip install -e ".[dev]"; cd ..
cd app; npm install; cd ..
```

**いつもの起動(ワンクリック):** リポジトリ直下の **`start-dev.bat` をダブルクリック**する。次をまとめてやる。

1. `git pull`(早送りできるときだけ。手元にコミットや衝突があれば止まって知らせる)
2. `core/pyproject.toml`・`app/package.json`・`app/package-lock.json` が前回から変わっていれば `pip install` / `npm install`
3. Ollama が止まっていれば `ollama serve` を裏で起動する(もう動いていればそれを使う。見つからなければ警告だけで先へ進む)
4. コアを別ウィンドウで起動(下の「ターミナル1」と同じ)し、準備ができるまで待つ
5. デスクトップアプリ(`npm run tauri dev`)を起動。**アプリを閉じるとコアも止まる**。3 で自分が起動した Ollama も止める(もとから動いていたものは触らない)

PowerShell から引数つきでも使える(1行ずつ):
```powershell
.\start-dev.bat --no-pull
```
```powershell
.\start-dev.bat --browser
```
`--no-pull` は手元の変更のまま試すとき、`--browser` はデスクトップアプリの代わりにブラウザ版(http://localhost:5173)、
`--no-install` は依存の確認を飛ばす、`--no-ollama` は Ollama を起動しない(Ollama なしの画面を確かめるとき)。
Ollama は PATH か既定のインストール先(`%LOCALAPPDATA%\Programs\Ollama`)から探し、`OLLAMA_HOST` でポートを変えていればそれに合わせる。
中身は `scripts/start_dev.py`。うまく動かないときは、下の手動の手順で切り分ける。

**手動で起動する(切り分け用)**

**チャット(ブラウザ):** ターミナルを2つ使う。
```powershell
# ターミナル1: コア(127.0.0.1:8765)
core\.venv\Scripts\python.exe scripts\dev.py
```
```powershell
# ターミナル2: 画面 → http://localhost:5173
cd app; npm run dev
```

**デスクトップアプリ:** ターミナル1でコアを起動したまま、ターミナル2を次に変える。
```powershell
cd app; npm run tauri dev
```
`npm run dev` が別に動いていると `Port 5173 is already in use` で止まるので、先に止める。

## アバター

three-vrm で VRM モデルを表示する。詳しくは `docs/learning/04-avatar-prototype.md`・`07-avatar-desktop-ui.md`・`18-avatar-outfit.md`。

**モデルはリポジトリに入れない**(配布規約で再配布禁止のものがあるため。`*.vrm` は `.gitignore` 済みで、CI でも検査する)。
私的なモデルはリポジトリの外(例: `persona_private\avatars\`)に置く。

**デスクトップ窓で:** `cd app; npm run tauri dev` → チャット窓の右上の**歯車(設定)**を開き、
「モデル(.vrm)」でファイルを選んで「アバターを表示する」をオンにする。
透明・枠なし・最前面で、透明な部分のクリックは下のアプリへ通る。キャラを掴むと窓ごと移動、ダブルクリックで表情・口パクの試験パネル。
トレイの SENTINEL アイコンからも「アバターを表示/隠す」「設定…」を選べる。

**ブラウザで試す:** `cd app; npm run dev` → http://localhost:5173/avatar.html(画面に `.vrm` をドロップ。
または `app\.env.local` に `SENTINEL_AVATAR_VRM=C:/path/to/model.vrm` の1行。このファイルも `.gitignore` 済み。
モーションファイルを試すときは `SENTINEL_AVATAR_MOTIONS=C:/path/to/motions` も書ける。ADR 0121)

## 設定画面

チャット窓の右上の歯車から開く(トレイの「設定…」でも可)。

| 節 | 変えられるもの | 保存先 |
|---|---|---|
| アバター | 表示・最前面・モデル・クリック透過・吹き出し・カーソルを見る・表情の強さ・居眠りまでの時間・チャットを横に出す、衣装(部位ごとの表示) | `%APPDATA%\dev.yuto.sentinel\shell-settings.json` |
| 声 | 読み上げ・話者・速さ・高さ・試し聞き | コアの DB |
| 気持ち | 疑似感情と関係性の初期化(確認つき) | コアの DB |
| 接続・ホットキー | 確認のみ | — |

使いながら調整する値(記憶の検索のしきい値、感情の半減期など)は画面に出さず、`{APP_DATA}/sentinel/config.yaml` に書く。
一覧と見直しの目安は [MAINTENANCE.md](MAINTENANCE.md)(手入れ帳)。

## 記憶の窓

チャット窓の上の帯にあるボタンから開く。タブは 一覧・グラフ・参照履歴・提案・気持ち・変更の記録・不具合の記録。
記憶の確認・直し・忘れる・元に戻す、整理係の提案の承認、エヴァの気持ちと関係性の移り変わりを見る。

## 文書・Claude Code スキル・PR の決まり

- `docs/health/` … 設計の健康診断(定期的に構造を測り、直す順番を決める。`scripts/arch_health.py`)
- `docs/learning/` … なぜこう作ったか・何でつまずいたかを残す学習ノート(読む順番は README)
- `.claude/skills/` … Claude Code で使えるスキル
  - `/sentinel-check` コミット前に CI と同じ検査を回す
  - `/windows-verify` Windows 実機での確認手順
  - `/learn-note` 変更を学習ノートにまとめる
  - `/adr` 設計判断を ADR として記録する
- `.github/pull_request_template.md` … PR の型。**Windows での確認結果は PR の「Windows での確認」欄に書いてからマージする**
  (確かめなかったときは「未確認(理由)」)

## 構成

```
core/                     Python コア(FastAPI。sidecar として配布)… テスト済み
  sentinel_core/
    __main__.py           起動・ハンドシェイク・stdin 監視
    api/http/ api/ws/     ルーター(受付のみ)/ WS ストリーム
    agent/                会話の1ターンを作る(記憶・感情・声をここで束ねる)
    character/            Character Pack(pack=ロード / persona=口調合成 / registry=切替)
    llm/                  LLM の抽象 + OpenAI 互換クライアント
    memory/               DB(store)、記憶づくり・思い出し・記憶のグラフ・整理係・話題
    emotion/              疑似感情(体・気持ち・ルール・脳波・区切りの判定・関係性)
    tts/                  読み上げ(VOICEVOX CORE / ENGINE)
    expression.py         返事の感情タグの取り出し
    events.py             WS イベントハブ
app/                      Tauri 2 + React UI
  src/features/chat/      チャット窓
  src/features/avatar/    アバター窓(three-vrm の描画・状態・表情・口パク)
  src/features/memory/    記憶の窓
  src/features/voice/     声の再生と設定
  src/features/settings/  設定画面(右上の歯車)
  src-tauri/              トレイ / ホットキー / 窓の管理 / sidecar 管理 / シェル設定
character_pack_template/  Pack の雛形(characters/ へコピーして使う)
scripts/                  dev 起動(start_dev.py はワンクリック起動)・sidecar ビルド・Pack の導入・VOICEVOX CORE の導入・感情のシミュレーター・設計の健康診断
docs/                     実装方針・仕様書(spec/)・ADR(adr/)・学習ノート(learning/)・健康診断(health/)
```
