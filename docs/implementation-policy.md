# SENTINEL デスクトップアプリ実装方針

仕様書 v3.0(§3 アーキテクチャ / §14 パッケージング)を実装に落とすための方針書。
本リポジトリの雛形コードはこの方針に従って書かれている。

- 仕様書本体: [`docs/spec/local-llm-assistant-仕様書-v3.md`](spec/local-llm-assistant-仕様書-v3.md)(旧v2は `spec/archive/`)
- Character Packの雛形: リポジトリ直下 `character_pack_template/`(`{APP_DATA}/sentinel/characters/{char_id}/` へコピーして使う)

---

## 1. 実装の大原則:S1とS2で「同じコア」を動かす

デスクトップアプリ化の最大の失敗パターンは「開発中はPythonスクリプト、配布時に
別物のパッケージ」になり、配布直前に動かなくなること。これを防ぐため、
**コアプロセスは起動モードだけが違い、コードは完全に同一**とする。

| モード | 起動者 | ポート | トークン | 終了契機 |
|---|---|---|---|---|
| **dev(S1)** | `make core-dev`(人間) | 固定 8765 | 固定 `dev-token` | Ctrl+C |
| **managed(S2〜)** | Tauri(sidecar) | 動的割当 | 起動毎ランダム | **stdin EOF(親死亡で自動終了)** |

差は `--dev` フラグひとつ。UIも同様に、Tauri内なら`get_core_info`コマンドで
接続先を取得し、ブラウザ開発時は環境変数の固定値へフォールバックする
(`app/src/api/client.ts`)。**「ブラウザで開発→Tauriで確認」が常に両立する。**

## 2. ハンドシェイクプロトコル(UI↔コアの結線)

コアは起動完了時に **stdoutへ1行だけ** 次を出力する:

```
SENTINEL_HANDSHAKE {"port": 52341, "token": "a1b2...", "pid": 1234, "version": "0.1.0"}
```

- Rust側(`sidecar.rs`)はstdout行を監視し、この接頭辞を見つけたらパースして
  アプリ状態に保存、フロントへ `core-ready` イベントを発火する
- 接頭辞方式にする理由:Pythonライブラリが起動時にstdoutへ何か出しても壊れない
- 以降の通信はすべて `http://127.0.0.1:{port}`(HTTP)と `/v1/stream`(WS)。
  認証は全リクエストで `X-Sentinel-Token` ヘッダ(WSはクエリ `?token=`)必須

## 3. プロセスライフサイクル(孤児プロセス対策)

仕様§14.2の「sidecarの孤児化」への実装解:

```
起動:  Tauri setup() → sidecar spawn → handshake受信 → core-ready
死活:  UIは /v1/system/health を接続失敗時にリトライ表示(ステータスレール)
終了:  Tauriプロセス終了 → 子プロセスのstdinパイプがEOF
       → コアのstdin監視スレッドが検知 → uvicornへgraceful shutdown
```

**「親が死ねば子はstdin EOFで自死する」**を基本線にすることで、OSごとの
プロセスグループ制御に依存しない。加えてRust側もExit時にkillを送る二重化。
dev モードではstdin監視を無効化する(ターミナルのstdinで誤終了しないため)。

## 4. リポジトリ内の実装状態マップ

2026-11-30 時点。コアのパッケージ構成は仕様 §5.1 から始まり、記憶・感情・声を足して育った。
会話の生成は `agent/` に隔離してある(エージェント基盤は ADR 0102 で Pydantic AI の予定。道具の呼び出しと一緒に入れる)。
構造の計測と評価は設計の健康診断(`docs/health/`)を参照。

| 領域 | 状態 | 対応ファイル | 決定 |
|---|---|---|---|
| コア起動・ハンドシェイク・認証 | ✅ | `__main__.py`, `auth.py`, `logging_setup.py` | 0101 |
| チャット API・WS ストリーム・イベントハブ | ✅ | `api/http/chat.py`, `api/ws/stream.py`, `events.py` | — |
| 会話ターンの生成(記憶・感情・声を束ねる) | ✅ | `agent/service.py`, `agent/prompts.py` | 0102(予定) |
| LLM クライアント(OpenAI 互換・Ollama。未接続なら通知だけ出して保存しない) | ✅ | `llm/client.py`(抽象), `llm/openai_compat.py` | — |
| Character Pack(ロード・口調・切替・Pack ごとのモデル) | ✅ | `character/` | 0111, 0112 |
| DB(版管理・移行前の自動複製。アプリ全体の表をここで定義) | ✅ | `db/store.py`・`db/migrations.py` | 0105 |
| 会話の記憶 v1(出来事・事実・固定枠・ハイブリッド検索) | ✅ 2026-11-29 | `memory/extractor.py`, `longterm/`, `recall.py`, `scheduler.py`, `embedder.py` | 0116 |
| 記憶のグラフ(もの・推測・整理係・話題・時間)と記憶の窓 | ✅ 2026-11-30 | `memory/graph/`, `inferrer.py`, `organizer.py`, `topics.py`, `api/http/memory_window.py`, `app/src/features/memory/` | 0117 |
| 疑似感情・関係性 | ✅ 2026-11-30 | `emotion/`, `api/http/affect.py`, 記憶の窓の「様子」→「気持ち」 | 0107, 0118 |
| 声(VOICEVOX CORE 同梱 / ENGINE)と口パク | ✅ | `tts/`, `api/http/voice.py`, `app/src/features/voice/` | 0108, 0113, 0115 |
| アバター窓(透明・状態・表情・吹き出し・衣装) | ✅ | `app/src/features/avatar/`, `app/src-tauri/src/avatar.rs`, `outfit.rs` | 0109, 0114 |
| Tauri シェル(sidecar・トレイ・ホットキー・窓・設定) | ✅ Windows 実機で確認(2026-11-22)。CI で clippy(Windows) | `app/src-tauri/src/*.rs` | — |
| チャット UI・設定画面 | ✅ | `app/src/features/chat/`, `settings/` | — |
| PyInstaller sidecar 化 | ✅ Windows で生成・起動を確認(2026-11-22)。CI で Windows/Linux の起動スモーク | `scripts/build_sidecar.py`, `scripts/smoke_sidecar.py` | 0110 |
| 道具の呼び出し・承認ゲート(AC-06) | ⬜ ロードマップ v1.4 §6.0 の順で(hub に `approval_required` だけ予約済み) | — | — |
| Web 検索と検索結果を使った返事 | ⬜ 次の機能(リファクタリングの後) | — | — |
| 音声入力(STT) | ⬜ | — | — |

**テストでのLLM差し替え:** `create_app(..., llm=モック)` のDI引数で行う
(アプリ生成後の `app.state.llm` 差し替えは `ChatService` が参照を掴んでいるため効かない)。
TTS・埋め込みも同じく `create_app(..., tts=, embedder=)` で差し替える。

## 5. 開発→配布のビルドパイプライン

```
[S1: 日常開発]
  make core-dev        # コアを固定ポートで起動(Ollama無しでも動く)
  make ui-dev          # Vite devサーバ(ブラウザで http://localhost:5173)
  make tauri-dev       # Tauriウィンドウで統合確認(devモードのコアに接続)

[S2: 配布ビルド]
  make sidecar         # PyInstallerでコアを単一実行ファイル化
                       #   → app/src-tauri/binaries/sentinel-core-{target_triple}
  make bundle          # tauri build(externalBinとしてコアを同梱。tauri.bundle.conf.json を重ねる)
                       #   → .msi / .dmg / .AppImage
```

- `externalBin` は `tauri.conf.json` ではなく **`tauri.bundle.conf.json`** に置く。
  基本設定に置くと、sidecar を未ビルドのままでは `tauri dev` もビルドスクリプトで失敗するため
- Tauriの`externalBin`は **`名前-{ターゲットトリプル}`** 命名を要求する
  (例: `sentinel-core-x86_64-pc-windows-msvc.exe`)。`build_sidecar.py`が
  `rustc -vV`からトリプルを取得して自動命名する
- PyInstallerは当面 `--onefile`(単一ファイル=externalBinに素直に載る)。
  起動が遅い場合は onedir + resources 方式へ移行(ADR起票の上)
- **sidecarスモークCI**(§14.2):✅ 導入済(2026-11-22)。`scripts/smoke_sidecar.py` が
  ビルド成果物を managed モードで起動→handshake→/health→stdin を閉じて終了、を確認する。
  CI の `sidecar` ジョブが Windows と Linux で実行

## 6. セキュリティ実装の要点(§13対応)

- コアは `127.0.0.1` バインド固定。0.0.0.0にする設定項目を**作らない**
- トークンはmanagedモードで起動毎に`secrets.token_urlsafe(32)`生成。
  ログにトークンを出さない(handshake行はRustが読むのみでログ保存しない)
- CORS は許可するoriginを限定する。**managedでも Tauri の画面のorigin(`http://tauri.localhost`・
  `https://tauri.localhost`・`tauri://localhost`)は許可が必要**(無いとUIからの fetch が
  プリフライトで拒否され、配布ビルドが動かない)。devではそれに加えて Vite(`localhost:5173`)を許可
- uvicorn のログは WS の `?token=` を `token=***` にマスクする(`logging_setup.py`)
- Tauri capabilities は `core:default` のみ(フロントに shell 権限を渡さない。
  sidecar起動はRust側の責務)

## 7. セルフレビュー: 既知の懸念点と導入すべきもの(2026-07-08)

リファクタリング後のコードベースに対する棚卸し。**検証済み:** Pythonテスト7件パス・
tsc+viteビルド成功。**未検証:** Rust/Tauri部分のコンパイル(要ローカル `tauri dev`)。

### 7.1 動作に関わる懸念(優先度高)→ ✅ 全件対処済み(2026-07-08)

| # | 懸念 | 対処(実装済み) |
|---|---|---|
| 1 | **並行生成の混線:** 生成中に同一セッションへ次のメッセージを送ると、2つの生成タスクが同じ`session_id`でtokenを流し、UIの応答バブルが交錯する | ✅ `ChatService`にセッション単位の`asyncio.Lock`で直列化。交錯の再現テスト付き(`test_concurrent_sends_are_serialized`)。Phase 2の`cancel`(barge-in・仕様§18.4)はこのロック点に挿す |
| 2 | **ハンドシェイクのタイミング:** handshake行がuvicornのlisten開始**前**に出力され、受信直後の`/health`が接続失敗し得る | ✅ `server.started`を待ってから出力(`_serve_with_handshake`)。契約を「handshake受信後はリトライ不要」に強化し、実プロセスspawnのスモークテストで検証(`test_handshake.py`=sidecarスモークCIのミニ版) |
| 3 | **health表示が一回きり:** Ollamaを後から起動しても`LLM OFFLINE`表示のまま | ✅ `useCore`が15秒周期で`/health`をポーリング。取得失敗時は`CORE ERROR`表示に落とす(§3「リトライ表示」) |

補足: テスト・CI用にデータディレクトリを`SENTINEL_DATA_DIR`環境変数で隔離可能にした
(スモークテストが実ユーザーデータを汚さないため)。

### 7.2 設計上の割り切り(単一ユーザー・ローカル前提。条件を満たしたら見直し)

| # | 割り切り | 見直し条件 |
|---|---|---|
| 4 | ~~同期SQLiteをイベントループ上で直接実行~~ | 🔶 2026-11-30 に計測し(`scripts/bench_memory.py`)、重い所(整理係の候補探し・しまい込み・話題・埋め込みの線張り)を `asyncio.to_thread` へ移した(健康診断 H1)。思い出しやグラフの画面など 100 ms に届かない処理はループの上のまま。数字は手入れ帳の「記憶の重さ」 |
| 5 | アクティブキャラがプロセスグローバル(`CharacterRegistry._active`) | セッション毎キャラが必要になったら`sessions.character_id`へ紐づけ直す |
| 6 | EventHubは全WS接続へファンアウト(UI側で`session_id`フィルタ) | 複数ウィンドウ・承認イベント(Phase 2)導入時にセッション購読制へ |
| 7 | ~~オフライン応答・エラー文言もassistantメッセージとして履歴保存される~~ | ✅ 解消(2026-11-22)。案内文は `notice` で表示し保存しない。モデルが生成した文だけを保存(§10) |
| 8 | WSトークンがURLクエリ(§2で規定どおり)・`_find_free_port`のTOCTOU | 低優先の既知事項として記録のみ |

### 7.3 導入すべきもの(推奨順)

1. **CI** — ✅導入済み(`.github/workflows/ci.yml`: pytest+フロントビルド)。
   ✅ **sidecarスモーク**(§5)も導入済み(2026-11-22)
2. ✅ **ruff + mypy / ESLint + Prettier**(仕様§5.4)— 導入済み(2026-07-08)。
   ruffはE/F/W/I/UP/B/SIM+`ruff format`、mypyは**strict**(`core/pyproject.toml`)。
   ESLintはflat config+react-hooks、整形はPrettier(`app/eslint.config.js`)。
   実行: `make lint` / 自動整形: `make fmt`。CIでも全チェックを強制
3. ✅ **パッケージマネージャは npm に統一**(2026-07-08)— 実体が`package-lock.json`
   だったためnpmを採用。Makefile・README・tauri.conf.json・CIすべてnpm表記に統一。
   仕様§4の「pnpm」からの意図的な逸脱として記録(uv化はPhase 2以降に検討)
4. 🔶 **ログ基盤** — uvicorn のロガーにトークンのマスクを挟んだ(`logging_setup.py`、2026-11-22)。
   ファイルへの保存や回転はまだ
5. ✅ **CSP** — `tauri.conf.json` の `app.security.csp`(配布)と `devCsp`(開発。Vite の HMR とインラインの準備スクリプトだけ追加で許す)を設定(2026-12-01、健康診断 L4)。外へは通信しない: アプリ自身・Tauri の呼び出し・手元のコア(127.0.0.1)・blob/data だけ。書体は同梱。Web 検索などで外の文や画像を出すときは、ここを見直す。各項目の理由は学習ノート 32
6. ✅ **ADR運用開始**(仕様 付録A)— `docs/adr/` に 0101〜(2026-11-22〜)
7. ✅ **設計の健康診断** — `scripts/arch_health.py` と `docs/health/`(2026-11-30)。大きな機能やリファクタリングの区切りごとに測って比べる
8. ✅ **PR の型** — `.github/pull_request_template.md`(2026-11-30)。Windows での確認結果を PR に残す

## 8. 次の実装ステップ(このコードベースからの継続)

2026-11-30 時点。順番はロードマップ v1.4 §6.0 が正。

1. **今:** リファクタリングと運用の見直し(健康診断 `docs/health/2026-11-30.md` の計画の順)
2. **次:** Web 検索と、検索結果を使った返事
3. その後: 評価セットと人格の一貫性テスト → 人格の「内面は独立」の更新 → 道具の呼び出しと承認ゲート(タイマー・リマインダー・メモ。読むだけから)
   → 自分から話しかける → 音声入力 → 夜の振り返り → エヴァの LoRA

## 9. 不具合修正の記録(2026-11-22)

2026-11-22 の調査で見つかった、デスクトップアプリとして起動・接続できない不具合を修正した。

| # | 不具合 | 修正 |
|---|---|---|
| B1 | managed で CORS を無効にしていたため、配布ビルドの画面からの fetch がプリフライト(OPTIONS)で 405 になり、コアに接続できない | Tauri の origin を常に許可(§6)。`tests/test_security.py` で回帰テスト |
| B2 | debug ビルドは sidecar を起動しないのに、画面は `get_core_info` の値を待つため、`make tauri-dev` が10秒でタイムアウトする | debug ビルドの `get_core_info` は dev コアの固定値(8765 / dev-token、環境変数 `SENTINEL_DEV_PORT` / `SENTINEL_DEV_TOKEN` で上書き)を返す |
| B2b | `externalBin` が基本設定にあり、sidecar 未ビルドだとビルドスクリプトが失敗する | `tauri.bundle.conf.json` に分離し、`make bundle` だけで重ねる |
| B2c | Rust がコンパイルできなかった(`sidecar.spawn()?` のエラー型不一致、`shutdown_core` のロックガードの寿命) | 修正。debug/release とも `cargo check`・clippy 通過 |
| B3 | ホットキーの押下と離上の両方で表示を切り替えるため、開いた直後に閉じる。Alt+Space は Windows のウィンドウメニューと衝突。登録失敗で起動ごと失敗する | 押下時のみ切替。既定を Ctrl+Shift+Space(失敗時 Ctrl+Alt+Space)にし、`SENTINEL_HOTKEY` で上書き可能。登録できなくても起動は続ける。**その後 ADR 0114 で既定を Alt+Space に戻した**(登録できれば Windows のウィンドウメニューより優先。使えなければ Ctrl+Shift+Space → Ctrl+Alt+Space) |
| B4 | uvicorn が WS の URL を `?token=` ごとログに出し、Rust 側が stderr に出力していた | uvicorn のロガーにマスクフィルタ |
| B5 | アイコンが 32×32 の png のみで、Windows ビルドに必要な `icon.ico` がない | `tauri icon` で一式を生成(元画像 `icons/app-icon.png`) |

**確認済(2026-11-22, Windows 実機):** `tauri dev` でdev コア接続・Ctrl+Shift+Space の開閉・トレイ、`tauri:bundle` でインストーラ生成と sidecar の自動起動(B9 は Windows では発生せず)。

## 10. 記憶の土台(2026-11-22)

2027年1月から会話を長期の一次記録として貯め始める前に、記録を汚さない・失わないための仕組みを入れた。

| # | 内容 | 実装 |
|---|---|---|
| B8 | DB の版管理がなかった | `db/migrations.py`(2026-11-30 の M4 までは `memory/store.py`)の `MIGRATIONS` に版ごとの SQL を並べ、`PRAGMA user_version` に適用済みの版を記録する。**版を上げるときは末尾に追加するだけで、既存の項目は書き換えない。** 中身のある DB を移行する前に `sentinel.db.bak-v{旧版}` へ複製する。版ごとに1トランザクションで、失敗した版は丸ごと取り消す。アプリより新しい版の DB は開かずに止める(`SchemaTooNewError`) |
| — | オフライン応答・エラー文が AI の発言として保存され、次のターンで LLM に渡っていた | LLM クライアントは推論サーバーが使えないとき `LLMUnavailableError` を送出し、`ChatService` が `notice`(warn)で表示する。保存するのはモデルが実際に生成した文だけ。途中で切れたらそこまでを保存し、何も生成されなければ assistant 発言を作らない |
| B6 | `config/config.default.yaml` が読まれず、既定値が `settings.py` と二重管理だった | 正は `settings.py` の `DEFAULTS`(sidecar 単体で動くよう外部ファイルに頼らない)。yaml は読むための写しとし、`tests/test_settings.py` で一致を検査する |
| B7 | 設定の `character.active` が起動時に反映されず、選んだキャラも再起動で汎用モードに戻った | 起動時のキャラは「前回選んだもの(DB の `kv`)> 設定の `character.active` > 汎用モード」。選び直すと `kv` に保存する。Pack が一時的に無いときは汎用モードで動くが、選択は消さない |
