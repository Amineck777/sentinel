# ADR 一覧

設計判断を1件1ファイルで記録する。番号は仕様書 v3 の 0001〜0003、AI_Vtuber_v2 の 0001〜0005 と衝突しないよう 0101 から。書き方は `.claude/skills/adr/SKILL.md`。

| ADR | 題名 | 状態 |
|---|---|---|
| [0101](0101-sentinel-as-single-codebase.md) | SENTINEL を唯一のコード基盤とし、AI_Vtuber_v2 は資産として移植する | Accepted |
| [0102](0102-pydantic-ai-for-agent.md) | エージェント基盤に Pydantic AI を採用する | Proposed |
| [0103](0103-wireguard-only-bind.md) | 頭脳を自宅サーバーへ移す際は WireGuard インタフェースにのみバインドする | Proposed |
| [0104](0104-zenoh-for-brain-bus.md) | Brain Bus の伝送に Zenoh を採用する(2028年) | Proposed |
| [0105](0105-sqlite-memory.md) | 記憶は SQLite(FTS5 + sqlite-vec)に統一し、一次記録と二次記録を分ける | Accepted |
| [0106](0106-persona-spec-is-source.md) | 人格の正は人格仕様書と学習データ、LoRA は派生物とする | Accepted |
| [0107](0107-pad-emotion.md) | 感情は PAD の内部状態とラベルの表出に分ける(0118 で拡張) | Accepted |
| [0108](0108-stock-tts-voices.md) | 音声は既製話者を既定とし、学習型TTSは権利の明確な音源に限る | Accepted |
| [0109](0109-three-vrm-avatar.md) | アバターは three-vrm で描画し、VTube Studio 連携を廃止する | Accepted |
| [0110](0110-deprioritize-distribution.md) | 配布(S2〜S4)の優先度を下げ、OSS公開は 2031年と 2036年に手法のみとする | Accepted |
| [0111](0111-original-main-persona.md) | 主人格はオリジナルとし、ユウカは私的 Pack とする | Accepted |
| [0112](0112-new-ollama-persona.md) | Ollama で使う人格は新しく作り、ユウカ LoRA の GGUF 化は行わない | Accepted |
| [0113](0113-pluggable-tts-voicevox-first.md) | TTS はコアの差し込み口(アダプタ)にし、まず VOICEVOX ENGINE(HTTP)で鳴らす | Accepted |
| [0114](0114-avatar-desktop-ui.md) | アバターは透明な別窓に常駐させ、状態はチャット窓が決めて送る | Accepted |
| [0115](0115-bundle-voicevox-core.md) | VOICEVOX CORE をコアに同梱し、アプリ無しで声を出す(ENGINE は選択肢として残す) | Accepted |
| [0116](0116-conversation-memory-v1.md) | 会話の記憶 v1:原文から「出来事」と「マスターの事実」を会話の区切りで作り、固定枠＋ハイブリッド検索で思い出す | Accepted |
| [0117](0117-memory-graph-on-sqlite.md) | 記憶のグラフは SQLite の表(ノード・エッジ・変更の記録)で作り、書き込みを1か所に集めて取り消せるようにする | Accepted |
| [0118](0118-pseudo-emotion-and-relationship.md) | 疑似感情 v1:体の層(疑似ホルモンと脳波モード)の上に、1件ずつの気持ちと関係性を載せる | Accepted |
| [0119](0119-web-search-core-decides.md) | ネット検索 v1:調べるかどうかは core が決め、結果は「資料」として枠に入れて渡す。道具は tools/ の土台に載せる | Accepted |
| [0120](0120-avatar-touch.md) | アバターに触れる:押し方はアバター窓が見分け、セリフと気持ちはコアが決める。断る部位は作らない | Accepted |
| [0121](0121-avatar-gestures-and-hands.md) | 仕草と手の動き:手は「手首の置き場所」で書いて IK で腕を解く。仕草は手続きで作り、ファイルは上乗せにする | Accepted |
| [0122](0122-avatar-stage-light-camera-background.md) | アバターの舞台:照明・カメラ・背景を「軽い既定値と上限つき」で足す。背景は透明モードと部屋モードの切り替え | Accepted |
| [0123](0123-tool-calling-and-approval-gate.md) | 道具と承認ゲート:道具は「振り分け役」が選び、書き換える前の許可は LLM の外で決めて待つ | Accepted |
| [0124](0124-proactive-talk.md) | エヴァから話しかける:いつ話すかはコードの決まりで決め、LLM は言葉を作るときだけ使う | Accepted |
| [0125](0125-voice-input-stt.md) | 音声入力:聞き取りは CPU の sherpa-onnx で行い、マイクは聞いている間だけ開く | Accepted |
| [0126](0126-keyboard-shortcuts-and-settings-tabs.md) | キー操作と歯車画面:どこでも効くキーは3つに絞り、歯車はタブで分ける | Accepted |
| [0127](0127-startup-splash-and-warmup.md) | 起動画面とエヴァの先読み:待ち時間に起動画面を出し、その間に LLM と声を読み込んでおく | Accepted |
| [0128](0128-hud-theme.md) | HUD テーマ:アプリ全体を起動画面と同じ「暗い地に光る細い線」の見た目にそろえ、いつもの見た目と歯車で切り替える | Accepted |
| [0129](0129-nightly-reflection.md) | 夜の振り返り:決まった手順をコードが進め、人格は「翌日の申し送り」と「手直しの提案」までにする | Accepted |
| [0130](0130-memory-tuning-export-knowledge.md) | 記憶の調整:実際の記憶で測ってから直し、Markdown は片道の書き出し、手元の資料は記憶と別の「知識」にする | Accepted |
| [0131](0131-memory-backup.md) | 記憶のバックアップ:毎日まるごと ZIP にして別のディスクへ写し、戻すのは次の起動で行う | Accepted |
| [0132](0132-encrypted-offsite-copy.md) | PC の外へのコピー:週1回、合言葉で暗号化した1ファイルを選んだフォルダへ置く(初めはオフ) | Accepted |
| [0133](0133-app-tools-and-mcp.md) | ほかのアプリの操作:外の道具は少数の日本語の道具に包み直し、話に出たアプリの分だけを見せる | Accepted |

Proposed はロードマップで決めた方針で、作者の確認後に Accepted に変える。
0102〜0104 はまだ着手していない(作るときに中身を確かめて Accepted にする)。
