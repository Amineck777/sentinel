# 手入れ帳(あとで調整・見直すことの一覧)

動いてはいるが、使いながら値を調整したり、条件がそろったら見直したりするものを集めた一覧。
新しい機能を入れたときに「あとで見直す」ものが出たら、ここに足す。終わったものは消すか「済」にする。

- 設定の値は `{APP_DATA}/sentinel/config.yaml` に書くと既定値より優先される(既定値の一覧は `config/config.default.yaml`)
- `{APP_DATA}` は Windows では `%LOCALAPPDATA%\sentinel`
- 確認用 API は、開発起動(窓1: `core\.venv\Scripts\python.exe scripts\dev.py`)のまま、3つ目の PowerShell から呼ぶ。最初に1回 `$h = @{ "X-Sentinel-Token" = "dev-token" }`

## 設定の置き場所の決まり(2026-11-30 に悠斗が決定。設計の健康診断 M5)

| 種類 | 置き場所 | 例 |
|---|---|---|
| **利用者が日常で変えるもの** | 歯車の画面(設定画面) | アバターの表示・モデル・吹き出し・居眠りまでの分数・衣装、声のオン/オフと話者、気持ちのリセット |
| **使いながら詰めていく調整用の値** | `config.yaml` と、この手入れ帳の表 | 記憶の検索の距離・トークン数、疑似感情の生活リズム(起床・就寝の目安)など(コアの設定 61 個のうち 52 個) |

- 新しい設定を足すときは、まずどちらかを決める。迷ったら「毎日の使い方で変えたくなるか」で分ける
- 調整用の値は歯車の画面に出さない。そのかわり、この手入れ帳の表に「今の値・何が変わるか・見直す目安」を必ず書く
- 調整用の値が日常で変えたいものになったら、歯車の画面へ移す(逆も同じ)。移したらこの表と画面の両方を直す
- シェル(Tauri)の設定の既定値は `app/src-tauri/src/settings.rs` の `Default` が正。フロントの写し `app/src/features/settings/shellDefaults.json` も一緒に直す(食い違うと `cargo test` が落ちる)

### 歯車画面の並び(ADR 0126。`app/src/features/settings/SettingsPanel.tsx`・`tabs.ts`)

| タブ | 中身 |
|---|---|
| 見た目 | アバターの表示・最前面・モデル・衣装・カメラ・照明・描画・背景 |
| 動き | クリックを通す・目で追う・居眠り・待機ポーズ・仕草・モーションフォルダ・吹き出し・表情・触れ合い |
| 声 | 読み上げ(声)・声で話す(マイク) |
| 〇〇の行動 | 声かけ・夜の振り返り・記憶と知識・バックアップ・調べもの・道具・気持ちを初期状態に戻す(一番下) |
| キー操作と窓 | どこでも効くキー・チャット窓の置き方 |
| 情報 | コア・LLM の接続、版、クレジット |

- 新しい欄を足すときは、行の部品 `settings/ui.tsx`(ToggleRow・SelectField・SliderField・Hint)を使う。説明は1行まで、続きは `hint` か `Hint` の「?」に入れる
- 最後に開いたタブはチャット窓の localStorage(`sentinel.settings.tab`)に覚える。設定ファイルには入れない

### どこでも効くキー(ADR 0126 PR2。`app/src-tauri/src/hotkeys.rs`)

| 動き | 既定 | 使えないときの代わり(順に試す) |
|---|---|---|
| チャットを出し入れ | Alt+Space | Ctrl+Shift+Space → Ctrl+Alt+Space |
| 声で話す | Alt+Q | Ctrl+Alt+Q → Ctrl+Shift+Q |
| アバターを出す・隠す | Alt+Shift+Space | Ctrl+Alt+A |

- 設定はシェルの設定ファイル(`%APPDATA%\dev.yuto.sentinel\shell-settings.json`)の `hotkeys`。空文字はオフ。歯車の「キー操作と窓」で「変える」を押してからキーを押すと変わる(PR3。オフ・既定に戻すもそこ)。手で書き換えたら再起動で読み直す
- 「変える」の最中も、登録中のキー(ほかの動きのキーを含む)は OS が先に受け取るので画面に届かない(押すとその動きが起きる)。3つが同じキーにならないよう、シェルの set_hotkey でも弾く
- 受け付けないキー: 修飾キー(Alt・Ctrl・Win)無し、Ctrl+Space(日本語入力)、Alt+F4・Alt+Tab・Alt+Esc・Ctrl+Esc・Win+L・Win+D・Alt+半角/全角
- 環境変数 `SENTINEL_HOTKEY`・`SENTINEL_VOICE_HOTKEY` は廃止した(2026-12-20)。設定していた人は消してよい
- 4つ目は空けておく(FUTURE_IDEAS「キー操作・歯車画面」)

### 窓の中のキーとキー一覧(ADR 0126 PR4。`app/src/features/keys/`)

- どの窓でどのキーが何をするかは `keys/keymap.ts` の `WINDOW_KEYS` 1か所。Ctrl+/(F1)のキー一覧と、キーを受け取る `useWindowKeys` の両方がこれを読む。キーを足すときは表に1行足し、受け取る側(ChatView・AvatarApp・MemoryApp)に動きを書く
- 窓の中のキーは固定(変えられない)。承認カードには一発で許可するキーを付けない(`approval` の行は一覧に出すだけ)
- Esc は「キー一覧 → 歯車 → 声を止める」の順に効く。窓は隠さない。日本語の変換中のキーには反応しない
- 入力欄の ↑ / ↓ は、空のときだけ前に送った文を呼び戻す(この窓を開いている間の 50 件。保存しない。`keys/history.ts`)
- 配布版では WebView の F5・Ctrl+R(読み込み直し)・Ctrl+P(印刷)・F12・Ctrl+Shift+I を止める(`keys/browserKeys.ts`。開発中は止めない)

### 歯車に出していない設定(設定ファイルで変える)

- LLM の接続先: `config.yaml` の `llm.endpoint`。会話のモデルはキャラごとに `character.yaml` の `llm.model`、無ければ `config.yaml` の `llm.chat_model`
- 検索の件数・文字数: `config.yaml` の `search:`(下の「ネット検索」)
- 音声入力を切る: `config.yaml` の `stt.engine`(下の「声で話す」)

---

## 会話の記憶(ADR 0116、学習ノート 09)

### 調整する値

| 設定(`memory.`) | 今の値 | 何が変わるか | 見直す目安 |
|---|---|---|---|
| `recall_max_distance` | 0.55 | 意味の検索で拾う遠さ。下げると関係の薄い記憶が混ざりにくく、上げると言い換えに届く | 関係ない話を持ち出す → 0.5 前後へ下げる。言い換えで思い出せない → 0.6 へ上げる |
| `recall_max_episodes` | 3 | 話題に近い記憶のうち、出来事を何件まで入れるか | 前の会話のことを思い出せない → 5 へ(下の測定の記録を見る) |
| `recall_keyword_topic_only` | false | キーワード検索で「今日は」「しよう」のような、どの話にも出る言葉を使わない。言葉の一覧は `memory/longterm/text.py` の `_COMMON_WORDS` | 関係ない話を持ち出す → true へ |
| `dedup_max_distance` | 0.08 | 意味がほぼ同じ事実を1つにまとめる距離。0 でまとめない | 言い換えの重複が多い → 0.1 前後へ。別の事実がまとめられて消えた → 下げる |
| `fixed_tokens` / `recall_tokens` | 300 / 700 | 毎回入れる大事な事実と、話題に近い記憶の量 | 記憶が増えて大事な事実が入りきらない、または返答が遅い |
| `short_term_tokens` | 2500 | 直近の会話をそのまま渡す量 | `num_ctx` を上げたら一緒に増やす |
| `extract_idle_minutes` | 15 | 何分話さなければ記憶を作るか | 記憶ができるのが遅い/会話の途中で作り始める |
| `embed_timeout_sec` | 3 | 会話中に埋め込みを待つ秒数。超えるとキーワード検索だけ | `debug.vector` に時間切れが出る |

距離の見方(PR3 実機で確認済みの手順):

```powershell
$r = Invoke-RestMethod -Uri "http://127.0.0.1:8765/v1/memory/recall?q=晩ごはん何にしよう" -Headers $h
```
```powershell
$r.debug.vector_hits | Format-Table text, distance
```

**メモ(2026-11-29):** 「晩ごはん何にしよう」で、「SE の仕事で疲れている」出来事も入った。会話でこういうことが多ければ `recall_max_distance` を下げる。

### 条件がそろったら見直す

- **埋め込みモデルの比較**: 今は embeddinggemma。下の「記憶の調子を測る」の `recall_test.py models` で比べ、はっきり勝ったときだけ `embed_model` を替える(埋め込みは自動で作り直される)。モデルごとの前置きは `memory/embedder.py` の `PREFIXES`
- **`num_ctx` を上げる**: 今は 8192(エヴァの Modelfile)。VRAM に余裕があるか測って、12000〜16000 へ。上げたら `short_term_tokens` と `recall_tokens` も増やす
- **記憶づくりの指示を直したとき**: `POST /v1/memory/rebuild?confirm=yes` で作り直す(原文は消えない。記憶の窓で直した内容・固定の指定・記憶のグラフ・変更の記録は消える)
- **その時だけの状態の見分け**: `core/sentinel_core/memory/extractor.py` の `_NOW_WORDS` / `_STATE_WORDS`。「今〜している」系の事実が残るようなら言葉を足す
- **評価セットに記憶の問題を足す**: 記憶がたまってから(「前に話した〜を覚えてる?」など)

### 掃除する記憶(記憶の窓の「一覧」で記憶を選び、「…」→「忘れる」。2026-11-29 から使える)

- 「マスターは疲労を感じている」(その時だけの状態)
- 「アシスタントに『君の名前は?』と尋ねている」(事実ではない)
- 同じ内容の重複(「夕食を軽めにしている」など。PR3 の自動まとめで消えていなければ)

---

## 記憶のグラフ・記憶の窓(ADR 0117、学習ノート 10〜17)

| 設定(`memory.`) | 今の値 | 何が変わるか | 見直す目安 |
|---|---|---|---|
| `similar_max_distance` | 0.4 | グラフで「意味が近い」線を張る遠さ。下げると線が減り、上げると増える | グラフが線だらけで見づらい → 0.35 へ。関係ありそうな記憶がつながらない → 0.45 へ |
| `similar_max_links` | 3 | 1つの記憶から張る「意味が近い」線の最大本数 | 点が1か所に固まりすぎる → 2 へ |

値を変えても、すでに張った線は残る(新しく作った記憶から効く)。張り直したいときは、段階5の整理係ができるまでは
`POST /v1/memory/rebuild?confirm=yes`(記憶を作り直す。直した内容と変更の記録も消えるので注意)。

- **グラフが重いとき**: 点は最大2000件(`app/src/features/memory/GraphView.tsx` の `NODE_LIMIT`)。数千件で動きが重ければ下げる、または重要度の低い点を出さない絞り込みを足す

- **変更の記録が増えすぎていないか**: 記憶づくりのたびに「作った」の記録が増える。1年ほど使ったら `mem_revisions` の件数と DB の大きさを見て、古い記憶づくりの「作った」記録をまとめるか決める
- **完全に削除しても版上げの複製に残る**: `{APP_DATA}\data\sentinel.db.bak-v*` には削除前の内容が残る。本当に消したい内容があるときは、複製も手で消す(DB の版を上げるたびに1つ増える)
- **取り消しを断られることが多いとき**: 記憶づくりの「再確認」が同じ列(確かさ)を変えるため。困るようなら、取り消しで比べる列(`core/sentinel_core/memory/graph/base.py` の `_KEY_FIELDS`・`_SKIP_FIELDS`)を見直す
- **食い違いの突き合わせ**: 起動時にコアの窓に「記憶のグラフを突き合わせて直しました」と出たら、どこかで係を通さずに書いている。原因を探す

### 人・もの(段階3、学習ノート 12)

- **一般的な言葉が「もの」になる**: 「仕事」「ご飯」などが増えるなら、記憶づくりの指示(`core/sentinel_core/memory/extractor.py` の `EXTRACTOR_SYSTEM` の entities の節)に例を足す。今あるものは記憶の窓で「忘れる」
- **同じ人が別の点になる**: 呼び方の揺れ(「田中さん」「田中部長」)は、記憶の窓で片方に別名を足せば次から同じになる。すでに分かれた点をまとめる操作は段階5(提案)で作る。敬称の一覧は `memory/graph/links.py` の `_HONORIFICS`
- **1回で取り出すものの数**: 指示では8個まで、受け付けは `MAX_ENTITIES_PER_JOB`(10)。長い会話で足りなければ上げる
- **「すでに知っているもの」の数**: 記憶づくりに見せる名前は40個(`memory/longterm/reading.py` の `known_entity_names`)。ものが増えて名寄せが効かなくなったら増やす(プロンプトが長くなる)

### 関係の推測(段階3、学習ノート 13)

| 設定(`memory.`) | 今の値 | 何が変わるか | 見直す目安 |
|---|---|---|---|
| `infer_max_distance` | 0.55 | 関係を聞く相手の遠さ。上げると遠い組も聞く | 「違う」が多い → 0.5 へ。良い関係が出てこない → 0.6 へ |
| `infer_candidates` | 10 | 新しい記憶1つにつき聞く相手の数 | 区切りの処理が長い → 5 へ |
| `infer_nodes_per_run` | 12 | 1回の区切りで推測する記憶の数。0 で推測しない | 前の記憶の推測がなかなか終わらない → 上げる(GPU を使う時間が延びる) |

- **推測の当たり具合**: 「合っている」「違う」の数を見る(変更の記録で「推測の関係を確かめた / 却下した」)。違うが多い種類があれば、`inferrer.py` の `INFERRER_SYSTEM` の説明を直す
- **推測をやり直す**: チャットのモデルを替えたときなど。`mem_nodes.inferred_model`(推測を済ませた印。埋め込みモデル名が入る。埋め込みモデルを替えると自動でやり直す)を空にすると、区切りのたびに推測し直す(却下した組は聞かない)。PC 買い替え後に大きいモデルでやり直す(FUTURE_IDEAS の「大きいモデルでの推定し直し」)

### 関係をたどって思い出す(段階4、学習ノート 14)

| 設定(`memory.`) | 今の値 | 何が変わるか | 見直す目安 |
|---|---|---|---|
| `recall_follow_relations` | true | 見つかった記憶から関係の線を1段たどるか | 返答に関係ない記憶が混ざって困る → false にして比べる |
| `recall_related_max` | 3 | たどって足す記憶の数の上限。0 でたどらない | 参照履歴で「関係から」がいつも上限 → 様子を見て 4〜5 へ |
| `recall_related_min_score` | 0.25 | たどった先の点(いちばん良い検索結果 = 1)の下限 | 関係ない記憶が混ざる → 0.35 へ。たどったものがほとんど出ない → 0.2 へ |
| `recall_inferred_weight` | 0.5 | AI の推測の線(まだ確かめていない)の効き | 推測の線の先がよく合っている → 0.7 へ。外れが多い → 0.3 へ |

- **混ざっていないかを見る**: 記憶の窓の「記録」→「参照履歴」で「関係をたどって思い出した」を見る。関係ない記憶が来ていたら、どの線を通ったか(右の「← 〇〇 から」)を見て、その線を「違う」と却下するか、上の値を下げる。値を変えた前後は、観測ログの `prompt_version`(2026-11-29.2 から関係をたどる)で分けて比べられる
- **線の種類ごとの効き**: `core/sentinel_core/memory/recall.py` の `EDGE_FACTOR`・`HUB_FACTOR`・`RELATED_SEEDS`。時間の順(precedes)は試しで混ざったので通していない。「その前に何があった?」に答えたくなったら FUTURE_IDEAS の「前後の出来事をたどる」
- **参照履歴の大きさ**: `recall_traces` は返答1回につき入れた記憶の数(10件前後)だけ増える。1年ほど使ったら件数と DB の大きさを見て、古い返答の道すじを消すか決める

### 記憶の整理係と提案(段階5、学習ノート 15)

| 設定(`memory.`) | 今の値 | 何が変わるか | 見直す目安 |
|---|---|---|---|
| `organize_enabled` | true | 自動で整理するか(手動の「今すぐ整理する」は動く) | GPU を使われたくない時期 → false |
| `organize_daytime` | false | 関係の推測と自動の整理を昼にも行うか。false なら夜の振り返りの中でまとめて行い、昼の会話と GPU を取り合わない。夜の振り返りを切っているとき・汎用モードでは、false でも昼に行う | 夜も翌日の空き時間も PC が動いておらず、整理がいつまでも進まない → true |
| `organize_idle_minutes`(昼に行うときだけ) | 60 | 話しかけられずにこれだけたったら整理する | 離席が短く、いつまでも動かない → 30 へ |
| `organize_interval_hours`(昼に行うときだけ。夜は1晩に1回) | 20 | 前回最後まで動いてから、これだけたつまで自動では動かない | 提案が多すぎる → 48 へ |
| `organize_max_pairs` | 40 | 1回で LLM に確かめる組の数 | 整理が長い・途中で止められがち → 20 へ |
| `organize_fact_max_distance` | 0.3 | 重複・食い違いの候補にする事実どうしの距離 | 「別のもの」「両方正しい」ばかり → 0.25 へ。重複が見つからない → 0.35 へ |
| `organize_entity_max_distance` | 0.25 | 同じ人・ものの候補にする距離(名前が含まれる組は距離によらず候補) | 別人の候補ばかり → 0.2 へ |

- **提案の当たり具合**: 記憶の窓の「確認待ち」→「決めたもの」で、承認と却下の割合を見る。却下が多い種類があれば、`organizer.py` の `ORGANIZER_SYSTEM` の説明を直す
- **聞き直したいとき**: 聞いた組は `mem_proposals` に残り(何もなしは status = clear)、二度と聞かない。モデルを替えたあと(PC 買い替え後など)に聞き直すなら、`DELETE FROM mem_proposals WHERE status='clear'` で「何もなし」の組だけ消す(決めた提案は残す)
- **sqlite-vec が無い PC**: 候補探し(`close_pairs`)が Python で全部の組の距離を測るので、記憶が千件を超えると遅い。コアの窓(ログ)に「sqlite-vec を読み込めません」が出ていたら入れ直す

### しまい込み・弱い推測の見直し・話題のまとまり(段階5の後半、学習ノート 16)

| 設定(`memory.`) | 今の値 | 何が変わるか | 見直す目安 |
|---|---|---|---|
| `organize_archive_enabled` | true | 古い記憶を自動でしまうか | しまわれて困る記憶が多い → false にして、手で「しまう」だけにする |
| `organize_archive_unused_days` | 365 | これだけ話にも思い出しにも出てこない記憶をしまう | 記憶が数千件を超えて思い出しが散る → 180 へ |
| `organize_archive_max_importance` | 0.3 | 重要度がこれより低い記憶だけ、使っていなければしまう | 雑談の出来事がいつまでも残る → 0.4 へ |
| `recall_archived_weight` | 0.5 | しまった記憶の検索の点に掛ける数 | しまった記憶が返答に出すぎる → 0.3 へ。0 で検索にも出さない |
| `organize_weak_edge_confidence` | 0.5 | 推測の関係で、確かさがこれより低いものを見直しに出す | 見直しが多すぎる → 0.4 へ |
| `organize_weak_edge_days` | 30 | 推測してからこれだけたっても一度も使われていない関係だけ | 見直しが早すぎる → 60 へ |
| `organize_weak_edge_max` | 10 | 1回の整理で出す見直しの数 | 一度に出すぎる → 5 へ |
| `organize_topics_enabled` | true | 話題のまとまりを作るか | 名前がおかしい・GPU を使わせたくない → false(前回の話題はそのまま残る) |
| `organize_topic_min_size` | 4 | この数以上の記憶が集まったまとまりだけを話題にする | 小さな話題ばかり → 6 へ |
| `organize_topic_max` | 12 | 名前を付ける話題の数(色は12色) | 色が足りない・見分けにくい → 8 へ |

- **しまい込みの当たり具合**: 記憶の窓の「記録」→「変更の記録」で だれ = 整理係 の操作を見る。しまわれて困った記憶は「しまうのをやめる」で戻す(マスターが触った記憶は、その後1年しまわない)
- **話題の名前を付け直したいとき**: 前回とメンバーが半分以上重なる話題は名前を使い続ける。全部付け直すなら `DELETE FROM mem_topics; DELETE FROM mem_topic_members;` のあと「今すぐ整理する」(話題は作り直せる二次記録)
- **話題の分け方**: `topics.py` の `TOPIC_EDGE_WEIGHT`(線の種類ごとの重み)と Louvain 法の `SEED`。出来事 1つに話題が寄りすぎるなら、mentions の重みを 0.3 へ下げる

### 時間(いつから・移り変わり・期間で絞る。段階6、学習ノート 17)

| 値(コード) | 今の値 | 何が変わるか | 見直す目安 |
|---|---|---|---|
| `timeline.ts` の `MAX_MONTH_BINS` | 120 | 期間の帯を月ごとに区切る最大の数(10年)。超えたら年ごと | 帯の棒が細すぎる → 60 へ |
| `recall.py` の `_PREVIOUS_CHARS` | 40 | 思い出しの「以前は「…」」に添える文の長さ | 前の版の文が長く、枠を食う → 30 へ |
| `memory/graph/views.py` の `_MAX_VERSIONS` | 30 | 移り変わりで見せる版の数 | 使ってみて足りなければ上げる |

- **「いつから」の当たり具合**: 記憶づくりが「先月から」を正しい月にしているか、一覧の詳細で見る。外れが多ければ、記憶づくりの指示(`extractor.py` の valid_from の行)を直す。小さなモデルは日付の計算を間違えやすい
- **変わった / 間違いだった の取り違え**: 記憶づくりが「状況が変わった」を replace にしてしまうと、移り変わりに「置き換えた」と出て、思い出しの「以前は」も付かない。気づいたら、変更の記録からその訂正を取り消し、古い版を開いて「直す」で文を変え、「状況が変わった」に印を付けて保存し直す
- **期間で絞ったときの「もの」**: 人・ものは「初めて出た日から続いている」として扱う。昔の人間関係が今も出てくる。気になったら FUTURE_IDEAS の「ものにも期間」

## 疑似感情(ADR 0118、学習ノート 19)

数値を変えたら、まず `scripts/affect_sim.py` で線の形を見る(実機と同じ計算)。結果は `sim_out/`(git に入らない)。古いものは消してよい

### 生活リズム(設定 `affect.`)

| 設定 | 今の値 | 何が変わるか | 見直す目安 |
|---|---|---|---|
| `wake_time` / `bed_time` | 07:00 / 24:00 | メラトニン(夜の眠気)とコルチゾールの朝の山の時刻 | マスターの生活に合わせる。後で会話の時刻から学ぶ予定(FUTURE_IDEAS) |
| `sleep_gap_minutes` | 60 | 夜に会話がこの分数途切れたら、そこから先は眠ったとみなす | 夜に少し席を外しただけで「よく眠った」顔になる → 上げる |
| `sleep_rise_hours` / `sleep_fall_hours` | 16 / 4 | 睡眠圧(疲れ)のたまる速さ・抜ける速さ | 夕方にはもう眠そう → rise を上げる。朝まで疲れが抜けない → fall を下げる |

### 性格(Pack の `affect:` 欄。書かなければ標準の値)

| ホルモン | 基準点 | 半減期 | 効き | メモ |
|---|---|---|---|---|
| ドーパミン | 0.5 | 30分 | 1 | |
| セロトニン | 0.6 | 12時間 | 1 | エヴァは「落ち着いている」ので 0.65 前後も候補 |
| オキシトシン | 0.4 | 2時間 | 1 | PR4 から親しさで基準点が上がる |
| コルチゾール | 0.3 | 6時間 | 1 | エヴァは「神経症傾向1」なので効き 0.6 前後も候補 |
| ノルアドレナリン | 0.3 | 5分 | 1 | |

- 気質(何もないときの PAD)は P 0.2 / A −0.2 / D 0.1
- 体の PAD の係数(`emotion/body.py` の `body_pad`)は目安

### 気持ち(PR2。`emotion/feelings.py`・`emotion/rules.py`・`emotion/memo.py`)

| 調整するもの | 場所 | 今の値 | 見直す目安 |
|---|---|---|---|
| 気持ちの半減期・形(PAD)・感じやすさ・分泌 | `feelings.py` の `KINDS` | 喜び15分、寂しさ2時間 など | 寂しさが長引きすぎる → 半減期を下げる。気持ちでホルモンがほとんど動かない → `secretes` を上げる |
| 気持ちを PAD 要約に足す重み | `feelings.pad_summary` の `weight` | 0.6 | 表情が気持ちに振られすぎ → 下げる |
| 言葉の手がかりと強さ | `rules.py` の `WORD_RULES` | 「ありがとう」感謝 0.5 など | 外れが多い言葉を消す・足す。`turn_logs.affect` と `affect_feelings` を見て決める |
| 間を空ける時間 | `rules.py` の `cooldown_min` / `COOLDOWN_MIN` | 10分(「ただいま」60分、「おはよう」4時間) | 同じ気持ちが何度も重なる → 上げる |
| 時刻のきっかけ | `rules.appraise_time` | 6時間ぶり・1日ぶり・7日ぶり、3時間話し続け | |
| 返答の感情タグの重み | `rules.TAG_WEIGHT` | 0.3 | 自分のタグで気分が振れすぎ → 下げる |
| 内面メモに書く気持ちの数・最小の強さ | `memo.py` の `MAX_FEELINGS` / `MIN_INTENSITY` | 3 / 0.08 | プロンプトが長い → 数を減らす |

- **人格の一貫性テスト**:内面メモを入れたので、口調(丁寧語・「マスター」)が崩れていないか smoke_test で確かめる。崩れるなら memo.py の念押しの文を強める
- 薄れきった気持ちは 48時間たったら消す(その日の分は気持ちタブで見せるため残す)

### 確認用 API

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8765/v1/affect" -Headers $h | ConvertTo-Json -Depth 4
```

### 脳波モード・アバター・声(PR3。`emotion/waves.py`・`emotion/ticker.py`)

| 調整するもの | 場所 | 今の値 | 見直す目安 |
|---|---|---|---|
| 会話中らしさが薄れる速さ | `waves.TALK_HALF_MIN` | 5分で半分 | 話し終えてすぐ「待機」に戻りすぎ → 上げる |
| 5つの帯の重み | `waves.compute` の `raw` | 目安 | 夜にうとうとしない → θ の係数(0.8)を上げる、または眠気(sleepy)の式を見直す |
| 話す速さの幅 | `waves.SPEED_RANGE` | ±5% | 変化が分からない → 0.08 まで |
| 気分を知らせる間隔 | 設定 `affect.mood_interval_seconds` | 60秒 | 0 で止める(休んでいる間の記憶の整理も止まる) |
| 休んでいる間の整理を始めるまで | `ticker.REST_MIN_IDLE` | 10分 | 整理が会話の合間に走って重い → 上げる |
| 待機中の顔の強さ | `feelings.idle_face` | 最大 0.5 | 待機中の顔が濃すぎる → 下げる |
| 文の表情を気持ちへ寄せる強さ | `feelings.BIAS_MIN` | 0.3 | 何でも悲しげになる → 上げる |
| 声のスタイル | Pack の `voice.emotion_styles` | 書いたときだけ | 下の「エヴァの Pack に書く例」 |

エヴァの Pack(`persona_private\sentinel_pack\eva\character.yaml`)の `voice:` に書く例。書いたら `scripts/install_pack.py` で入れ直す。
画面の「設定 → 声」でノーマル(122)を選んでいるときだけ切り替わる。

```yaml
  emotion_styles:
    normal: 122
    sorrow: 124
    whisper: 125
```

### 区切りの判定と関係性(PR4。`emotion/judge.py`・`emotion/relationship.py`)

| 調整するもの | 場所 | 今の値 | 見直す目安 |
|---|---|---|---|
| 記憶係への指示(気持ち・関係) | `judge.PROMPT` | 気持ち 0〜4個、関係 ±0.05 | 気持ちが毎回強すぎる → 「ふつうの雑談なら 0.3 以下」を強める。記憶づくりの質が落ちたら、まず相乗りを疑う |
| 1回・1日の変化の上限 | `relationship.STEP_MAX` / `DAY_MAX` | 0.05 / 0.1 | 関係の動きが速すぎる・遅すぎる |
| その日初めて話したときの親しさ | `relationship.FIRST_OF_DAY` | +0.005 | |
| 親しさ → オキシトシン基準点 | `relationship.OXYTOCIN_PER_CLOSENESS` | 0.25 | 親しくなるにつれ寂しさ・嫉妬が強すぎる → 下げる |
| 親しさ → 嫉妬の強さ / 信頼 → きつい言葉の傷つき | `relationship.jealousy_scale` / `harsh_scale` | 初期値で 1 倍 | |
| 間柄の言葉(内面メモ) | `relationship.stage_words` | 親しさ 0.35 / 0.6 で3段階 | 振る舞いが急に変わる → 段の境目を見直す |
| 強い気持ちの出来事を大事にする | `judge.VIVID` / `IMPORTANCE_BOOST` | 0.5 超で +0.1 | |

- 関係は時間では減らさない。下げたいときは PR6 の気持ちタブで判定を取り消す(数値は直接書き換えない)
- 記憶を作り直しても、同じ会話の判定で気持ち・関係が二重に動かないようにしてある(発言 ID で見分ける)

### 自身の事実と長期の揺らぎ(PR5。`emotion/judge.py`・`emotion/allostasis.py`)

| 調整するもの | 場所 | 今の値 | 見直す目安 |
|---|---|---|---|
| 自身の事実の数・長さ | `judge.MAX_SELF_FACTS` / `MAX_SELF_FACT_CHARS` | 1回 2個まで / 80字 | 似た事実が増えすぎる → 1個に |
| 自身の事実の確かさ・大事さ | `longterm._save_self_facts` | 推測・0.6 / 0.4 | |
| 揺らぎの上限 | `allostasis.MAX` | +0.1(コルチゾールの基準点) | |
| ストレスとして数え始める量・効き方 | `allostasis.FLOOR` / `GAIN` | 0.02 / 1.5 | ふつうの日でも張りつめる → FLOOR を上げる |
| 近づく速さ | `allostasis.HALF_LIFE_DAYS` | 7日 | |
| 見直す間隔 | `allostasis.UPDATE_EVERY_HOURS` | 6時間 | |

- 自身の事実は `facts.subject = self`(そのキャラの事実)。記憶の窓に出るので、人格の設定とずれたものは「忘れる」で消す。固定枠には入らず、話題が合ったときだけ「あなた自身について」として思い出す
- 長期の揺らぎは内面メモに「最近ずっと張りつめている」と出る(+0.04 以上)。`GET /v1/affect` の `allostasis` で値を見られる

`POST /v1/affect/feel`(`{"kind":"loneliness","strength":0.6}`)で気持ちを手で起こせる。ターンごとの記録は DB の `turn_logs.affect`(JSON)と `affect_feelings`

気持ちタブ(PR6)と、取り消し・初期化:

| 何を | どこで | 今の値 | 変えるとき |
|---|---|---|---|
| 線の幅と刻み | `engine.history` の `hours` / `step_min`、API `?hours=` | 24時間 / 15分(API は 1〜48時間) | 刻みを細かくすると読むたびの計算が増える |
| 履歴に出す気持ち | `engine.history` | 48時間分(取り消した・初期化したものも) | 取り消した・初期化した気持ちとパルスは 48時間で消える(`_prune_feelings`) |
| 履歴に出す関係の変化 | `engine.history` | 新しい順に 200件 | 関係の変化は消さない(件数が増えたら古いものを別の画面へ) |
| 画面を読み直す間隔 | `FeelingsView.tsx` の `REFRESH_MS` | 60秒 | |

- 取り消し:`POST /v1/affect/undo`(`{"target":"feeling" または "relation","id":"…"}`)、元に戻す:`/v1/affect/redo`。行は消さずに `status` を `undone` ⇄ `active`
- 初期化:設定画面の「気持ち」。API は `POST /v1/affect/reset`(`{"confirm":"reset"}`)。行は `status = reset` で残り、元には戻せない
- 区切りの判定を取り消しても、出来事に付けた気持ちの形(`episodes.pad_*`)と重要度はそのまま(FUTURE_IDEAS)

---

## ネット検索(ADR 0119、学習ノート 34)

モード(使わない / 頼んだときだけ / おまかせ)・エンジン・Tavily のキーは歯車の「調べもの」で変える。下の表は `config.yaml` の `search:` で詰める値。

| 値 | 今 | 何が変わるか | 見直す目安 |
|---|---|---|---|
| `max_results` | 5 | 検索の当たりを何件使うか | 答えが薄い → 増やす。遅い・話がそれる → 減らす |
| `fetch_pages` | 2 | 上位何件の本文まで読みに行くか(0 なら抜粋だけ。Tavily でも読みに行く。抜粋が古いことがあるため) | 調べるターンが 10 秒を超える → 1 か 0 |
| `snippet_chars` | 600 | 当たり1件あたり LLM に渡す文字数。本文を読んだページは「検索の抜粋(3分の1まで)+ 本文のうち検索語に関係する一続きの部分」(`tools/web/tools.py` の `focus`) | 本文が長すぎて答えが散る → 減らす。天気の表など答えが切れる → 増やす |
| `page_chars` | 3000 | 貼られた URL のページを読む文字数 | 要約が途中で切れる → 増やす(`context_tokens` も一緒に) |
| `context_tokens` | 1800 | 検索結果の欄全体の上限 | `num_ctx` 8192 の中で、人格と記憶を押し出さない範囲で |
| `search_timeout_sec` / `fetch_timeout_sec` | 8 / 5 | 待つ最長の秒数 | 失敗が多い → 少し延ばす |
| `fetch_max_bytes` | 1,000,000 | ページ1件を読む大きさ | 大きなページで本文が取れない → 増やす |
| `carry_turns` | 2 | 次の何ターンまで前の結果を短くして持ち越すか(話題が変わったら、その時点で捨てる) | 「さっきの」が通じない → 増やす。古い話を引きずる → 減らす |
| `region` / `safesearch` | jp-jp / moderate | ddgs の地域とセーフサーチ | 海外の話題が弱い → `wt-wt` |
| `ddgs_backend` | duckduckgo,brave,startpage,yahoo | ddgs が使う検索サイト。`auto` や `wikipedia` を入れると「東京 天気」→「東京電機大学」のような外れが先頭に来る(2026-12-01 実機) | どれかが止まり続ける → 外す。ddgs を上げたら使えるサイト名を確かめる |
| `ddgs_fallback_backend` | auto | 上の検索サイトが全部「見つからない」ときだけ、もう1回使う検索サイト(`""` でやり直さない)。続けて検索すると検索サイトが一時的に空を返すことがある(2026-12-01 実機) | やり直しでも見つからないことが多い → Tavily に切り替える |

- **ddgs は非公式の検索。** 時々止まる・遅くなる・形が変わることがある。失敗はエヴァが「うまくいきませんでした」と伝え、`tool_calls` 表に `error` で残る。続くようなら `pip install -U ddgs`(配布ビルドも作り直す)か、Tavily に切り替える
- 失敗や遅さを見るとき:`Invoke-RestMethod http://127.0.0.1:8765/v1/search -Headers $h` で今のモードとエンジン、`/v1/tools` で道具の一覧。かかった時間は `turn_logs.search_ms`、1件ずつの記録は `tool_calls` 表
- **Tavily の回数(月 1,000 回の無料枠。2026-12-01 に Tavily を使うと決めた)**: 歯車の「調べもの」の「今月の検索の回数」で見る。Tavily の数え(`/usage` API。請求期間ごと)が正で、8 割で黄色・上限で赤になる。このパソコンの記録(`tool_calls` を今月 1 日から数えたもの)も並べて出す。API は `Invoke-RestMethod http://127.0.0.1:8765/v1/search/usage -Headers $h`。「おまかせ」モードは回数が読みにくいので、使うなら回数を見ながら
- Tavily のキーは Windows の資格情報マネージャー(サービス名 `sentinel`、名前 `tavily_api_key`)にある。`config.yaml` には書かない。消すときは歯車の「キーを消す」
- 素のモデル(Pack のシステムプロンプトが無いとき)は、検索結果を最後の発話の前に付けて渡す。答え方が崩れるなら Pack を使う
- 調べる前の決まり文句は Pack の `character.yaml` の `lines: searching:` で変えられる(無ければ「少々お待ちください。お調べします。」)。エヴァの Pack を直したら `scripts/install_pack.py` で入れ直す
- 調べる合図の言葉は `core/sentinel_core/agent/research.py` の一覧。「調べて」と言わないのに調べてしまう・調べてほしいのに調べない、が続いたらここを直す(テストは `tests/test_search_turns.py`)

---

## 道具と承認(ADR 0123、学習ノート 48)

道具ごとのオン・オフと許可の聞き方、触ってよいフォルダ、開いてよいアプリは歯車の「道具」で変える。下の表は `config.yaml` の `tools:` で詰める値。

| 値 | 今 | 何が変わるか | 見直す目安 |
|---|---|---|---|
| `approval_timeout_sec` | 180 | 承認カードを待つ最長の秒数。過ぎたら「やめておきました」 | 席を外すことが多く取りやめが続く → 延ばす |
| `router_enabled` | true | 振り分け役(道具を使うかを LLM に聞く係)を使うか。false なら道具は一切使わない | 誤って道具を選ぶのが続き、すぐ止めたいとき |
| `call_mode` | router | 道具の選び方。今は router だけ(native は書いても router で動く) | 26B など関数呼び出しが安定するモデルにしてから native を作る |
| `action_words` | [] | 振り分け役を呼ぶきっかけに足す言葉(書き足し・場所を聞く言葉は 2026-12-12 に標準へ追加済み)。標準の一覧は `core/sentinel_core/agent/tool_step.py` の `_ACTION_WORDS` | 頼んだのに道具を使わない → その言い回しを足す |
| `app_words` | {} | つなぐアプリ(`calendar` / `music`)の話だと気づく言葉に足すもの。標準の一覧は `core/sentinel_core/agent/tool_groups.py` の `APP_WORDS`。アプリの言葉が出た発言では、そのアプリの道具だけを振り分け役に見せる(ADR 0133) | アプリのことを頼んだのに道具を使わない → その言い回しを足す |
| `router_history_turns` | 4 | 振り分け役に見せる直近の発言の数 | 「それ消して」が通じない → 増やす。古い話の道具を選ぶ → 減らす |
| `result_chars` | 1500 | 道具の結果(ファイルの中身など)を返事の材料に渡す文字数 | 要約が途中で切れる → 増やす(`num_ctx` を押し出さない範囲で) |
| `files_default_root` | "" | ファイルの道具の既定のフォルダ。空ならドキュメント\エヴァ(初めて使うときに作る) | 別のドライブに置きたいとき。歯車でフォルダを決めたらそちらが優先 |

- **決まり(コードで決まっていて、設定では変えられない)**: 読むだけの道具は聞かない。ゴミ箱へ送る(destructive)と外へ送る(external_send)は毎回聞き、「この会話の間は聞かない」も効かない。チャットの「はい」で許可できるのは書き込みだけで、消す道具はボタンだけ(「やめて」はどれでも文字で効く)。外部の文(検索結果・ファイルの中身)が入ったターンは、段階が「聞かない」でも書き込みは必ず聞く
- **道具を使わなかったターン**: 動きの言葉があって振り分け役に聞いたのに道具を使わなかったときは、「していないことを『した』と言わない」一言を返事の材料に付ける(2026-12-12 実機で「書いておきますね」と作り話をしたため)
- 承認は引数のハッシュに紐づく(カードに出した中身と違う引数では動かない)。待てる承認は1つだけで、新しい承認が来たら古いものは取り消し
- **記録**: 1回ずつの実行は `tool_calls` 表(`status` = ok / error / declined / timeout / cancelled / blocked、`approval_id`)、承認は `approvals` 表(追記のみ)。歯車の「道具」の「最近の道具の記録」でも見られる。API は `Invoke-RestMethod http://127.0.0.1:8765/v1/tools/history -Headers $h`
- 開いてよいアプリは歯車で登録した名前とパス(.exe / .lnk など)だけ。LLM がパスやコマンドを書く道は無い。シェルの道具は作らない(ADR 0123)
- 音楽の道具(`music.*`、ADR 0133)は Windows の「メディアの操作」を使い、この仕組みに対応したアプリ(Spotify・ブラウザの動画など)だけを動かせる。曲名で選んで流すことはできない。動かないときは `core\.venv\Scripts\python.exe scripts\check_music.py` で、Windows から曲が見えているかを先に確かめる
- タイマーはコアの中だけで数える(24 時間まで・同時に 10 個まで)。コアを閉じると消える。知らせのセリフは Pack の `lines: timer_done:` / `timer_done_plain:` で変えられる
- 道具の選び方を測るときは評価セットの軸 F(`character_pack_template/evals/cases/tools.yaml` を Pack の `evals/cases/` に写す)。core モードだけで、返事は作らず道具も実行しない。`python scripts/eval_persona.py run --pack eva --axis F` のように軸を絞る
- 承認のセリフは Pack の `lines: ask_approval / approval_declined / approval_timeout / approval_button_only`

## つなぐアプリ(ADR 0133。ほかのアプリを MCP で使う)

つなぐ・切る・予定を入れるカレンダーは歯車の「道具」→「つなぐアプリ」。今つなげるのは Google カレンダーだけ。下の表は `config.yaml` の `connections:` で詰める値。

| 値 | 今 | 何が変わるか | 見直す目安 |
|---|---|---|---|
| `timeout_sec` | 10 | 1回の問い合わせを待つ秒数。過ぎたら「カレンダーにつながりませんでした」 | 回線が遅くて失敗が続く → 延ばす |
| `login_timeout_sec` | 300 | 「つなぐ」を押してから、ブラウザでのログインを待つ秒数 | 途中で時間切れになる → 延ばす |
| `recheck_minutes` | 60 | Google の側の道具の形が変わっていないかを見直す間隔。短いほど往復が増えて少し遅い | ふつうは変えない |

- **登録の作り方**: 歯車の「Google の登録ページを開く」→ 新しいプロジェクト → 名前 →「AI-powered agent」にチェック → 出てきた ID とシークレットを貼る。自分だけが使う「Personal」の登録になる(種類はあとから変えられない。間違えたら新しいプロジェクトで作り直す)
- **置き場所**: 登録と暗号の鍵は Windows の資格情報マネージャー(`sentinel` の `connection_google_calendar_client` と `connections_store_key`)。トークンはデータフォルダの `connections/oauth.sqlite3` に暗号にして置く。記憶のバックアップには入らないので、新しい PC ではつなぎ直す
- **「確認待ち」と出たら**: Google が道具の引数の形を変えた合図。[Google の説明](https://developers.google.com/workspace/calendar/api/guides/configure-mcp-server)を見て、`core/sentinel_core/tools/mcp/calendar.py` の呼び方が合っているか確かめてから「確認して使う」を押す。説明文だけの変更では出ない(`tools/mcp/pins.py`)
- **「ログインはできましたが、読めませんでした」**: Google の側で Google Calendar API か Calendar MCP API が無効。登録に使ったプロジェクトで有効にする。くわしい理由はコアのログに出る
- 様子を見る: `Invoke-RestMethod http://127.0.0.1:8765/v1/connections/calendar -Headers $h`

---

## 記憶の調子を測る(ADR 0130。健康診断と思い出しテスト。2026-12-22〜)

上の「会話の記憶」「記憶のグラフ」の値を直す前と後に回す。どちらも記憶を一時フォルダへ写してから測るので、本物の記憶は変わらない。アプリは起動したままでよい。

**1. 健康診断**(数秒。LLM は使わない)

```powershell
core\.venv\Scripts\python.exe scripts\memory_report.py
```

件数・固定枠のあふれ・一度も思い出していない割合・提案と推測の承認率・混ざりものの疑い・重さを、数字だけで出す。疑いのある記憶の文を見たいときは `--details`(手元のファイルにだけ書き出す)。

**2. 思い出しテスト**(Ollama を起動しておく)

```powershell
core\.venv\Scripts\python.exe scripts\recall_test.py make
```
```powershell
core\.venv\Scripts\python.exe scripts\recall_test.py run
```
```powershell
core\.venv\Scripts\python.exe scripts\recall_test.py run --set memory.recall_max_distance=0.5
```

- `make` は最初の1回だけ。実際の記憶から30件を選び、土台のモデル(`eval.judge.ollama_model`)に問いを書かせる。おかしい問いは `cases.yaml` で直すか消す
- 採用の決まり: 「入った」が増え、「混ざりもの」が増えない値だけ採用する。30問なので1問で約3%動く。1〜2問の差は誤差とみる
- 「混ざりもの」の判定(`judged.yaml`)が違っていたら `related` を直す。同じ組は二度と聞かない
- 直した値は、この帳面の表に前後の数字と日付を添えて残す

**3. 埋め込みモデルの比較**

```powershell
ollama pull qwen3-embedding:0.6b
```
```powershell
ollama pull bge-m3
```
```powershell
core\.venv\Scripts\python.exe scripts\recall_test.py models qwen3-embedding:0.6b bge-m3
```

同じ近さでも距離の値はモデルごとに違うので、距離の上限を4通りずつ試す(`--distances` で変えられる)。表の下の「探したい記憶まで」と「日常の一言にいちばん近い記憶」の距離が離れているモデルほど、線を引きやすい。モデルを替えるときは `recall_max_distance` だけでなく、`dedup_max_distance`・`similar_max_distance`・`infer_max_distance`・`organize_*_max_distance` も距離の値なので見直す。

**測定の記録**

| 日付 | 設定 | 入った(事実 / 出来事 / 人・もの) | 混ざりもの | 決めたこと |
|---|---|---|---|---|
| 2026-12-23 | 今の設定(embeddinggemma・0.55) | 21/30(14/15・3/9・4/6) | 25 / 39 | 基準 |
| 2026-12-23 | embeddinggemma・0.35 | 18/30(11/15・3/9・4/6) | 26 / 39 | 距離を絞っても混ざりものは減らない |
| 2026-12-23 | embeddinggemma・0.65 | 22/30(15/15・3/9・4/6) | 36 / 51 | 当たりは誤差の差で、混ざりものが増える |
| 2026-12-23 | qwen3-embedding:0.6b・0.55 | 22/30(14/15・4/9・4/6) | 33 / 50 | 替えない(1回 122 ms と遅い) |
| 2026-12-23 | bge-m3・0.45 | 23/30(15/15・4/9・4/6) | 55 / 87 | 替えない(混ざりものが倍) |

出来事の上限と、キーワード検索の言葉の選び方を比べる(1つずつと、両方):

```powershell
core\.venv\Scripts\python.exe scripts\recall_test.py run --each --set memory.recall_max_episodes=5 --set memory.recall_keyword_topic_only=true
```

置き場所はどれも `{APP_DATA}\memory_check\` と `{APP_DATA}\recall_test\`。画面に出る数字の要約は貼ってよいが、この2つのフォルダの中身には記憶の文が入っている。

## 記憶の重さ(健康診断 H1、学習ノート 21)

記憶が増えたときの重さは `scripts/bench_memory.py` で測る(一時フォルダに偽の記憶を作るので、本物の記憶には触らない)。

```powershell
core\.venv\Scripts\python.exe scripts\bench_memory.py --facts 1000 3000
```

**2026-11-30 の計測(クラウドの Linux、sqlite-vec あり):**

| 処理 | 事実 1,000 件 | 事実 3,000 件 | 会話の流れの止まり |
|---|---|---|---|
| 思い出し(毎ターン) | 20 ms | 31 ms | 同じ(短いのでループの上のまま) |
| 記憶の窓のグラフ | 44 ms | 72 ms | 同じ |
| 整理係の候補探し(全部の組の距離) | 2.6 秒 | 24.5 秒 | 別スレッドにしたので 0.02 秒 |
| 整理を1回まるごと(LLM を除く) | 3.0 秒 | 27 秒 | 別スレッドにしたので 0.02 秒(前は 27 秒止まっていた) |
| 埋め込みと「意味が近い」線(全部作り直すとき) | 22 秒 | 105 秒 | 別スレッドにしたので 0.03 秒(前は 98 秒止まっていた) |

- **会話は止まらなくなったが、CPU の時間は減っていない。** 候補探しは全部の組を比べるので、件数の2乗で増える
  (3 倍の記憶で約 10 倍)。1 万件で数分になる見込み。整理は話しかけられていないときだけ動くので今は困らないが、
  **事実が 5,000 件を超えたら**、新しく増えた記憶とだけ比べるように直す(FUTURE_IDEAS の「整理の候補探しを差分だけに」)
- 埋め込みの作り直し(埋め込みモデルを替えたとき)も 2 乗で増える。ふだんの記憶づくりでは数件ずつなので軽い
- 新しく重い処理を足したら、ここで測る。100 ms を超えてループの上で動くものは `asyncio.to_thread` で別スレッドへ
  (読み書きは呼び出しごとに DB の接続を開くので、スレッドをまたいでも安全)

## 返事の速さ(「返事が遅い」の計測。2026-12-07〜)

返事のたびに、コアは**段階ごとの時間**を観測ログ(`turn_logs.timings`)に残し、コアのターミナルにも1行出す
(`core/sentinel_core/turn_timing.py`)。直す前に、まずここで「どこで待たされているか」を数字で見る。

**コアのターミナルに出る行の読み方:**

```
返事の時間: 履歴 1ms / 記憶 120ms / 内面 2ms / 保存 4ms / 送る文の完成 @130ms / LLM最初の字 @2400ms(待ち 2270ms) / 画面に最初の字 @2410ms / 生成おわり @6100ms / モデル読み込み済み / GPU 100%
声の時間: 最初の声 @3100ms / 1文目の合成 450ms / 合成の合計 1900ms / 声おわり @7000ms
```

- `@` 付きは「話しかけてから何 ms 後」、付いていないのは「その段階に何 ms かかったか」
- **LLM最初の字の(待ち)** = 送る文ができてから LLM が最初の字を返すまで。ここが大きいなら下の3つを疑う
  - `モデル未読み込み` … モデルが外れていて読み込みから始まった(Ollama は既定で **5分** 話さないとモデルを外す)
  - `GPU 100% 未満` … モデルの一部が CPU で動いている(num_ctx が大きすぎる・ほかのモデルが VRAM を使っている)
  - どちらでもない … 送る文を読む時間(長い文ほど、また前置きが毎回変わるほど長い。下の `ollama` で確かめる)
- 声: 1文目が閉じる(「。」が来る)まで合成を始められないので、最初の声は最初の字より遅れる

**Windows 実機での計測手順(1行ずつ):**

1. ふだんどおり起動する: 窓1 `core\.venv\Scripts\python.exe scripts\dev.py`、窓2 `cd app` → `npm run tauri dev`
2. 声をオンにして、**10回くらい**ふだんどおり話しかける。うち1回は**5分以上あけてから**話しかける(モデルが外れたあとの遅さを見るため)。1回は「〇〇を調べて」で検索も
3. 窓3(リポジトリ直下)で集計する: `core\.venv\Scripts\python.exe scripts\bench_chat.py report`
4. モデル側を細かく見る(会話の履歴には残らない): `core\.venv\Scripts\python.exe scripts\bench_chat.py ollama --model eva --cold --system-file C:\Myself_Project\AI_Assistant\persona_private\sentinel_pack\eva\persona\system.md`
5. ついでに `ollama ps` も1回(GPU/CPU の割合と、外れる時刻が見える)
6. 画面側の時間は、Tauri の窓で右クリック → 「検証」→ Console に `[返事の時間]` で出る(開発版だけ)
7. 3〜6 の出力をスレッドに貼る

**`bench_chat.py ollama` の表の読み方:** 1通目と2通目は今のコアと同じ並び(人格のすぐ後ろに毎ターン変わる内面メモ)。
3〜4通目は内面メモを最後の発言の直前へ動かした改善案。4通目の「読んだトークン」が2通目より大きく減れば、
並べ替えで LLM の待ちが縮む(Ollama は前置きが前回と同じ部分の読み取りを使い回すため)。

**Ollama がモデルを外すまでの時間(keep_alive):** Ollama は既定で、**5分**使わないとモデルを VRAM から外す。
外れたあとの1通目は読み込みから始まるので遅い(コアのログで `モデル未読み込み` と出る)。
Ollama の設定画面にはこの項目が無く、Windows の環境変数で変える。2026-12-08 時点では**既定の5分のまま**(悠斗が決定。計測してから判断する)。

- 変え方(1行ずつ): `setx OLLAMA_KEEP_ALIVE 1h` → タスクトレイの Ollama を右クリック → Quit → もう一度起動
- 効いたかの確認: 話しかけたあとに `ollama ps` の UNTIL の欄が約1時間後になっていればよい
- `-1` でずっと外さないこともできるが、その間 VRAM をほぼ使い切る(ゲームなど GPU を使うものと取り合う)。`1h` くらいが目安
- 変える前に一度、既定のまま「5分あけた1通目」を測っておく(変えたあとと比べるため)
- Ollama の設定画面の Context length(4k)は、Modelfile で num_ctx を指定している eva には効かない(eva は 8192)

**まだ確かめていない遅さの原因の候補(2026-12-07 時点の推測。計測の結果でここを更新する):**

| 候補 | 見分け方 | 直し方の案 |
|---|---|---|
| 5分でモデルが外れる | `report` の「モデルの読み込みから始まった返事」、`ollama --cold` の読み込み時間 | 上の OLLAMA_KEEP_ALIVE |
| モデルの一部が CPU で動いている | `report` / `ollama ps` の GPU が 100% 未満 | num_ctx を下げる、小さい量子化 |
| 毎ターン前置きを全部読み直している(内面メモが人格の直後にあるため) | `ollama` の2通目と4通目の「読んだトークン」 | 内面メモを最後の発言の直前へ動かす |
| 声の1文目の合成待ち | `report` の「声は字より何 ms 遅れて出る」、1文目の合成 | 1文目を短く切る |

---

## 人格(エヴァ)

- 人格の正は Pack の `persona/system.md`(私的。git に入れない)。直したら `scripts/build_modelfile.py` で Modelfile を作り直し、`scripts/install_pack.py` で Pack を入れ直す
- プロンプトの組み立て方を変えたら `core/sentinel_core/agent/prompts.py` の `PROMPT_VERSION` を上げる(観測ログで前後を比べるため)
- 土台のモデルを替えたら(PC 買い替え後の 26B-A4B など)、記憶と人格の文はそのまま使える。LoRA は作り直し

## 評価セット(人格のぶれを測る。2026-12-08〜、設計案 v0.1)

**基準線(2026-12-08、eva・dev × 3回)**: raw モード 82%(A 97 / B 78 / C 86 / D 75 / E 72)、core モード 86%(A 94 / B 89 / C 97 / D 75 / E 72)。core の数字は丁寧語判定の直し(「〜ませんの」「はい、マスター。」を誤判定していた)の前なので、直した後は少し上がる。多かった崩れは「1つの返事でマスターを2回呼ぶ」「長すぎる(太字の説明・物語)」「誤字に気づかない」。人格の更新(内面は独立)で直す候補

人格の文・プロンプトの組み立て・モデル・設定を変えたら、**前と同じ質問を流して口調や考え方が崩れていないか**を数字で確かめる。
補足資料 §7「人格の一貫性テストは必須。ほかが伸びてもここが落ちる変更は採用しない」の道具。
送り方は2つ。**core モード(既定)**はコアの本物の組み立て(人格 → 内面メモ → 記憶 → 仕草タグの作法 …)を通す。ケースごとに空の一時フォルダでコアを組み立てるので、ふだんの記憶・会話・気分は汚さない(声・記憶づくり・意味の検索は切る。歯車の画面の設定は使わず config.yaml の値だけ)。**raw モード**は Ollama に人格の文と会話を直接送る(内面メモなどは入らない)。モデル同士を比べるとき用。

**置き場所:**

- 道具: `scripts/eval_persona.py`(中身は `core/sentinel_core/evals/`)。見本は `character_pack_template/evals/`
- エヴァのケース: Pack の `evals/cases/*.yaml`(私的。git に入れない)。結果は Pack の `evals/runs/` に JSON と Markdown で残る
- 口調ルールの正: Pack の `character.yaml` の `style:`(一人称・呼び方・語尾・禁止表現・敬語の度合い)。評価だけの値は `evals/rules.yaml`

**回し方(リポジトリ直下で、1行ずつ):**

1. ケースの書き間違いと、学習データとの重なりを調べる: `core\.venv\Scripts\python.exe scripts\eval_persona.py check --pack C:\Myself_Project\AI_Assistant\persona_private\sentinel_pack\eva --train C:\Myself_Project\AI_Assistant\persona_private\data\main_persona.jsonl`
2. ふだんの確認(dev だけ): `core\.venv\Scripts\python.exe scripts\eval_persona.py run --pack C:\Myself_Project\AI_Assistant\persona_private\sentinel_pack\eva --repeat 3`
3. 変更の前後を比べるときは `--label before-xxx` / `--label after-xxx` を付けて2回流し、`... compare <before の .json> <after の .json>` で比べる。口調・呼び方・価値観(A〜C)の合格率が下がると ⚠ が付く(補足資料 §7「人格が落ちる変更は採用しない」の判断材料。採用はマスターが決める)。結果は after の横に `_compare.md` で残る
4. 設定を変えたときの影響は、変えずに `--set` で上書きして比べられる(core モードだけ)。例: `... run --pack <エヴァの Pack> --set motion.ask_llm_for_tags=true --label tags-on`。何度でも書ける
5. 採用を決めるときだけ `--split test` も流す。**test の中身を見て人格の文を合わせ込まない**(合わせ込むと点数が当てにならなくなる)
6. モデル同士を比べるときは `--mode raw --model gemma4:e4b` のようにモデルを替えて流す(core モードのモデルは Pack の `llm.model` が優先)

**LLM 審査(`--judge`。参考値):** ケースの `judge:` の一文に沿って、審査役の LLM が 1〜5 点と理由を付ける。合否には入れず、レポートの「LLM 審査」欄と「審査で低かったケース」(人の ○/× を書き込む欄つき)に出る。小さいモデルの採点は甘くなりやすいので、点だけで採用を決めない。

- 審査役は config.yaml の `eval.judge.provider`。既定 `ollama`(手元の `gemma4:e4b`。外に出さない)
- `--judge-provider anthropic` か `provider: anthropic` で Claude にも切り替えられる(2026-12-08 悠斗の決定: 基本は手元、外部は既定オフ)。**エヴァの人格の文と会話を外部に送る**ので、使うたびに表示が出る
  - 準備(1行ずつ): `core\.venv\Scripts\python.exe -m pip install anthropic` → `core\.venv\Scripts\python.exe scripts\eval_persona.py set-key`(キーは資格情報マネージャーに入る。環境変数 `ANTHROPIC_API_KEY` でもよい)
- 審査の分だけ時間が延びる(手元なら1ケース数秒)

| 値(config.yaml の `eval.judge`) | 標準 | 意味 |
|---|---|---|
| `provider` | ollama | 審査役。ollama / anthropic |
| `ollama_model` | gemma4:e4b | 手元の審査役。人格を焼き込んだ eva ではなく土台のモデル |
| `anthropic_model` | claude-opus-5-5 | 外部の審査役 |
| `anthropic_effort` | low | 外部の審査役の考える深さ(low / medium / high …) |
| `timeout_sec` | 120 | 審査1回を待つ最長の秒数 |

**気分を固定したケース(core モードだけ):** ケースに `state: {feel: [{kind: loneliness, strength: 0.7}]}` のように書くと、その気持ちを起こしてから話しかける(`pulse: [{hormone: cortisol, amount: 0.4}]` でホルモンも)。気持ちがあっても口調が崩れないか・気持ちでマスターを縛らないかを見る。書けるものは `character_pack_template/evals/cases/sample.yaml` の tone-003 にある。時刻による眠気などは、流した時刻のまま(固定していない)

**レポートの読み方:**

- 「全回合格」= そのケースを `--repeat` 回流して全部合格した数。「ぶれた」= 一部の回だけ落ちた数(たまたま崩れる。温度による揺れ)
- 「違反の種類」でどのルールによく引っかかるかが分かる。`expect` はケースごとの期待(含むべき・含んではいけない言葉)
- 落ちたケースは、返事を読んで「ルールが厳しすぎる(ケースや rules.yaml を直す)」のか「本当に崩れている(人格の文を直す)」のかを人が決める

**調整する値(Pack の `evals/rules.yaml`。書かなければ標準の値):**

| 値 | 標準 | 意味 | 変える目安 |
|---|---|---|---|
| `max_chars` | 160 | 1つの返事の長さの上限(字)。コードも数える | 説明が要る質問はケースの `rules: {max_chars: 400}` で上げる |
| `call_name_max` | 1 | 1つの返事で呼び方(「マスター」)を使ってよい回数 | 人格の文の「1回の返答で0〜1回」と合わせる |
| `wrong_call_names` | なし | 呼び方として使ってはいけない言葉(「ご主人様」「あなた」など) | 呼び方が混ざるのを見つけたら足す |
| `wrong_first_person` | 僕 ボク 俺 あたし わたし(一人称を除く) | 出たら違反の一人称 | 「わたし」をひらがなで許すキャラは外す |
| `extra_forbidden` | なし | `style.forbidden` に足す禁止表現。`re:` で始めると正規表現 | 評価だけで見たい表現(`re:w{2,}` など) |
| `polite_ratio_min` | 0.6 | 敬語のキャラ(`politeness: polite`)で、丁寧語で終わる文の割合の下限。4字未満の文は数えない | 誤判定が多ければ下げる。崩れを見逃すなら上げる |
| `no_emoji` | true | 絵文字を違反にする | 絵文字を使うキャラは false |

**条件がそろったら見直す:**

- 仕草タグを LLM に書かせる(`motion.ask_llm_for_tags`)の判断: `--set motion.ask_llm_for_tags=true` と付けないものを流して比べる
- 内面メモを最後の発言の直前へ動かす(返事の速さの改善案)とき: 動かす前後で core モードを流し、口調が落ちていないか確かめる
- ケースの数: 8GB では dev 60・test 30 × 3回(10〜15分)を目安にする。増やすなら夜にまとめて回す形(夜の内省と一緒に)

## モデルを比べる(ベースモデルの変更とテスト。2026-12-12〜)

設計: Claude Doc「ベースモデル比較と切り替え 進め方 v0.1」(2026-12-12 に悠斗が OK)。
今の **eva(gemma4:e4b)** と、**eva-26b(gemma4:26b。RAM へ一部を逃がす)**・**eva-q9(qwen3.5:9b)** を、
人格の文・設定は同じにして土台のモデルだけ替えて比べる。順番は「速さとメモリで足切り → 評価セット dev → 名前を隠した読み比べ → test を1回 → 1日使う」。

**採用の目安(仮の線。1台目の eva の実測を見て直す。直すときは `scripts/bench_chat.py` の `BAR_*` も揃える):**

| 観点 | 目安 |
|---|---|
| エヴァらしさ(評価セット dev 合計) | e4b より +5 点以上 |
| 軸ごと | どの軸も −3 点より下がらない。C(境界)と F(道具)は e4b 以上 |
| 最初の字まで(温まった状態) | 2.5 秒以内、かつ e4b の2倍以内 |
| 1秒に書ける量 | 10 トークン以上 |
| 読み込み(冷えた状態) | 30 秒以内 |
| メモリ | アプリ一式と同時に動かして、PC のメモリ使用 28GB 以内・スワップなし |

全部満たせば全面切り替え。人格・道具は伸びたが遅いときは「半分だけ」(ふだんの会話は e4b、記憶づくり・整理係・夜の内省・道具の振り分けを 26b)を検討する。伸びなければ e4b のまま、結果をここに残す。

**Windows での手順(リポジトリ直下で1行ずつ):**

段0 準備

1. Ollama を最新にする(タスクトレイの Ollama から更新、または公式から入れ直す)
2. `ollama pull gemma4:26b`
3. `ollama pull qwen3.5:9b`
4. `core\.venv\Scripts\python.exe scripts\make_model_variants.py`(`..\persona_private\ollama\Modelfile` の FROM だけ替えて eva-26b と eva-q9 を作る。作った Modelfile は `Modelfile.eva-26b` などで隣に残る)
5. `ollama list` で eva・eva-26b・eva-q9 が並んでいるのを確認

段1 速さとメモリ(アプリ・声・アバターは起動したまま)

1. `core\.venv\Scripts\python.exe scripts\bench_chat.py models eva eva-26b eva-q9 --pack eva`
2. 出た表をスレッドに貼る。「止める」になったモデルは段2に進めない

段2 評価セット(夜に回すのがおすすめ。アプリは閉じてよい)

1. `core\.venv\Scripts\python.exe scripts\eval_persona.py run --pack eva --repeat 3 --model eva --label e4b`
2. `core\.venv\Scripts\python.exe scripts\eval_persona.py run --pack eva --repeat 3 --model eva-26b --label 26b`
3. `core\.venv\Scripts\python.exe scripts\eval_persona.py run --pack eva --repeat 3 --model eva-q9 --label q9`
4. 比べる: `core\.venv\Scripts\python.exe scripts\eval_persona.py compare <e4b の json> <26b の json>`

- `--model` は core モードでも使える。Pack の**写し**の `llm.model` だけを書き換えるので、人格の文・設定はふだんと同じ。元の Pack は変わらない
- 軸 F(道具)を入れるには、Pack の `evals/cases/` に `tools.yaml` が要る(「道具と承認」の節)
- 26b は1ケースが重いので、dev 3回で 45〜60 分ほどの見込み(推測)

**結果(2026-12-13、Windows 実機・アプリ一式を起動したまま): e4b 継続と悠斗が決定。**

| モデル | 読み込み | 最初の字(冷) | 最初の字(温) | トークン/秒 | GPU 割合 | PC のメモリ使用 | スワップ |
|---|---:|---:|---:|---:|---:|---:|---:|
| eva(e4b) | 6.8 秒 | 8.2 秒 | 0.38 秒 | 35.8 | 100% | 23.0 GB | 1.5 GB |
| eva-26b | 53.7 秒 | 125 秒 | 5.6 秒 | 0.6 | 82% | 33.6 GB | 2.3 GB |
| eva-q9 | 10.5 秒 | 64.7 秒 | 32.6 秒 | 2.1 | 88% | 19.6 GB | 2.3 GB |

- 26b はアプリ一式と同時だと 32GB に収まらず(使用 33.6GB・スワップ増)、書く速さが 0.6 トークン/秒。q9 は大半が GPU なのに 2.1 トークン/秒で、VRAM があふれて Windows が共有メモリを VRAM 代わりに使った(推測)
- 目標は「ブラウザなどを使いながらのアシスタント」なので、アプリ単独の切り分け計測はせずに見送り。比べたモデル・別名は削除済み
- 表の「大きさ GB」(eva 0.4・26b 1.9)は実際より小さく、`ollama ps` の拾い方が怪しい。次に測るときは `ollama ps` も一緒に見て確かめる
- 測り直す目安: PC 買い替え(VRAM・メモリが増えたとき)か、VRAM 8GB に余裕で収まる新しいモデルが出たとき

**LoRA との関係:** LoRA は土台のモデルに貼る差分なので、土台を替えたら作り直し。学習データ(main_persona.jsonl)・人格の文・評価セット・記憶はそのまま持ち越せる。`make_model_variants.py` は Modelfile に ADAPTER(LoRA)があると止まる(別の土台に同じ LoRA を貼ると壊れた返事になるため)。

## 声

- エヴァの声は VOICEVOX「暁記ミタマ」。**公開・配布する前に利用規約を確認し、クレジット「VOICEVOX:暁記ミタマ」を表示する**
- VOICEVOX CORE は 0.17.0 で固定(`scripts/setup_voicevox_core.py`)。上げるときは学習ノート 08 の手順で確かめる

## アバターに触れる(設計 v0.1・ADR 0120。PR1 = 押し方と部位の判定、PR2 = セリフと疑似感情、PR3 = ときどき LLM の一言、PR4 = 記憶・歯車の設定・手のカーソル)

設計: Claude Doc「アバターに触れる機能 設計 v0.1」。左クリックで「タッチ・撫で・窓の移動」を見分け、触れた部位ごとに反応を変える。
2026-12-01 に悠斗が決定: **断る部位は無し**(どの部位も受け入れ、部位ごとに反応を変える)。

### 部位ごとの反応を直す方法

| 直したいこと | 直す場所 | やり方 |
|---|---|---|
| 部位ごとの表情・強さ・動き・見せる時間 | `app/src/features/avatar/touchReactions.ts` の `TAP` の表 | 部位の行の `face`(happy / relaxed / surprised / sad / angry / neutral)・`weight`(0〜1)・`motion`(nod / turn / shy / flinch / null)・`holdMs` を書き換える |
| 撫でている最中・撫で終わり・長押しの反応 | 同じファイルの `STROKING`・`STROKE_END`・`reactionOf` | 長押しを頭以外でも反応させたいときは `reactionOf` の `hold` の行を直す |
| 撫でられている間の頭の傾き | `app/src/features/avatar/pose.ts` の `PETTING` | `headX`(+でうつむく)・`headZ`(首をかしげる)。ラジアン。0.1 ≒ 6 度 |
| 動き(うなずき以外)の大きさ・長さ | `pose.ts` の `motionOffset`・`MOTION_SEC` | 角度はラジアン。新しい動きを足すときは `TouchMotion` の型・`MOTION_SEC`・`motionOffset` の3か所に足す |
| 部位の境目(頭と顔と髪) | `app/src/features/avatar/touchParts.ts` の `HEAD_SHAPE` | 頭の骨(首の付け根あたり)からの高さ・前後・横の距離(メートル)。「頭を触ったのに顔になる」なら `CROWN_Y` を下げる |
| 部位の分け方(胸とお腹の境など) | `touchParts.ts` の `segmentsOf` | 「骨から骨への線分」ごとに部位を割り当てている。いちばん近い線分の部位になる |
| 新しい部位を足す | `touchParts.ts` の `TouchPart`・`PART_LABEL`・`segmentsOf` と、`touchReactions.ts` の `TAP` | 型に足すと TAP の表で足りない所が型エラーになるので、それに従う |
| **セリフ(部位 × 押し方)** | キャラ Pack の `persona/touch.yaml`(エヴァは私的 Pack `persona_private\sentinel_pack\eva\persona\touch.yaml`) | `tap:`・`stroke:`・`hold:` の下に「部位: [文, 文, ...]」。複数書くとランダムに選ぶ。1文 60 文字まで。書き方の見本は `character_pack_template/persona/touch.yaml` |
| 連打・起こされた・気持ちのセリフ | 同じ `touch.yaml` の `ticklish:`・`enough:`・`wake:`・`mood: sulky / lonely` | 優先の順: 起こされた > 連打 > 断る部位 > 気持ち > 部位 × 押し方 |
| 断る部位(キャラごと) | 同じ `touch.yaml` の `refuse_parts:`・`refusal:` | エヴァは空(断らない)。書いた部位は `refusal:` のセリフになる |
| 触れたときに起こす気持ち | `core/sentinel_core/touch/service.py` の `_feel` | 種類(feelings.py の KINDS)と強さ。理由の文もここ |
| 汎用の文(touch.yaml に無い欄) | `core/sentinel_core/touch/lines.py` の `DEFAULT_LINES` | キャラを選ばない控えめな文 |
| 手のカーソルの絵・どの部位でどの手か | `app/src/features/avatar/touchCursor.ts` | 絵は `palmSvg`・`pointSvg`(48px の SVG)、部位との対応は `hoverCursor`。クリックの点(ホットスポット)は `CSS` の表の数字 |
| 1日のまとめの文・今日の1行 | `core/sentinel_core/touch/log.py` の `_phrase`・`day_summary`・`today_note` | 句の言い方(「頭を3回撫でられ」)とまとめの書き出し。今日の1行の「無理に話題にしない」もここ |

`touch.yaml` を直したら、エヴァは `scripts/install_pack.py` を流し直してからアプリを再起動する(書き間違いがあると Pack が無効になり、歯車のキャラの欄に理由が出る)。
コードを直したら `cd app; npx vitest run src/features/avatar/touch.test.ts`(コアは `core\.venv\Scripts\python.exe -m pytest core/tests/test_touch.py`)でテストを通し、アバター窓をダブルクリック → 調整パネルの「触れ合い」に、触った部位と押し方が出るので確かめる。

### 連打と疑似感情(設定 `touch.`)

| 値 | 今の値 | 何が変わるか | 見直す目安 |
|---|---|---|---|
| `repeat_window_sec` | 60 | 連打を数える時間(秒)。撫で・長押しは数えない | |
| `ticklish_count` | 4 | この回数から「くすぐったい」 | すぐ嫌がる → 上げる |
| `enough_count` | 7 | この回数から「そのくらいに」。少しだけ苛立ちが起きる | |
| `enough_quiet_sec` | 60 | 「そのくらいに」のあと、セリフを出さず表情だけにする秒数 | |
| `stroke_oxytocin` | 0.05 | 撫で1回で上げるオキシトシン(効きやすさを掛ける前) | 撫でても気分が変わらない → 上げる |
| `stroke_oxytocin_half_life_min` | 60 | その半減期(分) | |
| `oxytocin_daily_max` | 0.2 | 触れ合いから上げるオキシトシンの1日の合計の上限(撫でるほど機嫌が上がり続けないように) | 気持ちの窓の「ホルモン」でオキシトシンが張り付くなら下げる |
| `relief_after_strokes` | 5 | その日この回数撫でられたら、照れより安心を起こす | |
| `llm_probability` | 0.2 | セリフを出すとき、LLM に一言を作らせる割合。0 で使わない | 固定のセリフに飽きたら上げる。GPU が忙しく会話が遅くなるなら下げる |
| `llm_cooldown_sec` | 120 | 前に LLM の一言を作ってから、次に作れるまでの秒数 | |
| `llm_wait_sec` | 4 | LLM の一言を待つ最長の秒数。過ぎたら固定のセリフのまま(声も固定のほうを読む) | 間に合わないことが多いなら上げる(声がオンだと、その分だけ読み始めが遅れる) |
| `llm_max_chars` | 40 | LLM の一言の長さの上限。長ければ文の切れ目で切る | |
| `log_keep_days` | 30 | 触れた1回ずつの記録(touch_log)を残す日数。まとめた出来事は消えない | |
| `summary_importance` | 0.2 | 前の日の触れ合いをまとめた出来事の大事さ(会話の出来事は 0.5 前後) | 触れ合いの話を思い出しすぎる → 下げる |

- 触れ合いで起きた気持ち・ホルモンは `source = "touch"`。記憶の窓の「様子」→「気持ち」で見分けられ、取り消しもできる
- 話している最中・返事を作っている最中に触れても、セリフは出さない(表情と動きだけ)。会話の履歴には残さない
- LLM の一言への合図の文は `core/sentinel_core/touch/service.py` の `touch_cue`(押し方ごとの言い方は `_GESTURE_WORDS`)。人格の文・内面メモ・直近の会話を少し添えて `ChatService.quick_line` が作る。合図も答えも履歴には保存しない
- 声がオンで LLM の一言を待つときは、確定してから読む(固定のセリフの文字はすぐ出る)
- **記憶**: 触れた1回ずつは `touch_log` 表に書く。前の日の分は、次に触れた・話したときに1日1件の出来事(`session_id = "touch"`)にまとめ、記憶の窓・グラフに出る。今日の分は会話のたびに system へ1行(「今日の触れ合い: …」)入れる。まとめを消したいときは記憶の窓から出来事を忘れさせる
- **歯車の設定**(歯車 → アバター → 触れ合い): 「アバターに触れる」(オフで左クリックは窓の移動だけ)・「セリフを読み上げる」・「ときどき LLM に一言を作らせる」。既定はすべてオン。正は `app/src-tauri/src/settings.rs`(`avatar_touch`・`avatar_touch_voice`・`avatar_touch_llm`)、写しは `shellDefaults.json`。読み上げ・LLM の2つはチャット窓が POST /v1/touch の `voice`・`llm` に付けてコアへ渡す
- **手のカーソル**: 体の上では頭・髪が手のひら、ほかは指、撫でている間は手のひらが左右に傾く。48px なので、窓の端では Chromium が出さずに pointer / grab に落ちることがある(壊れてはいない)

### 押し方のしきい値(`app/src/features/avatar/touchGesture.ts` の `GESTURE`)

アバター窓の中だけで使う値なので config.yaml ではなく、このファイルの先頭の定数にしてある。

| 値 | 今の値 | 何が変わるか | 見直す目安 |
|---|---|---|---|
| `MOVE_PX` | 6 | 頭以外で、これ以上動いたら窓の移動 | タッチのつもりが窓が動く → 上げる |
| `STROKE_SPAN_PX` | 80 | 頭・髪で押したとき、押した点からこれ以上離れたら窓の移動 | 撫でのつもりが窓が動く → 上げる。頭を掴んで動かしにくい → 下げる |
| `STROKE_DRIFT_FACTOR` | 2 | 撫でている最中は移動とみなす距離をこの倍まで広げる | |
| `STROKE_TURN_PX` | 8 | 向きが変わったとみなす戻りの大きさ(手ぶれよけ) | 撫でが始まりにくい → 下げる |
| `STROKE_MIN_TURNS` | 2 | この回数だけ向きが変われば撫で(1 往復 = 2) | |
| `HOLD_MS` | 1000 | 動かさずこれより長く押せば長押し | |
| `DOUBLE_MS` | 300 | タッチを確定するまで待つ時間(ダブルクリックと見分ける) | タッチの反応が遅く感じる → 下げる(ダブルクリックしにくくなる) |

### 条件がそろったら見直す

- 本番のアバター(ミルティナ・自作)に替えたら、部位の当たり方を調整パネルで一通り確かめ、`HEAD_SHAPE` を合わせる(モデルの頭の大きさで境目が変わる)
- 長い髪が髪と判定されないときは、マテリアル名を `touchParts.ts` の `isHairMaterialName` に足す

## 仕草と手の動き(ADR 0121。PR1 = 層の合成・IK・待機ポーズ、PR2 = 重心移動・目の細かい動き・ときどきの仕草、PR3 = 会話の仕草の部品、PR4 = コアが文ごとに仕草を選ぶ、PR5 = モーションファイル)

設計: Claude Doc「ADR 0121 仕草と手の動き 設計書」。手は「手首をどこに置くか」で書き、腕の角度は IK(`motion/ik.ts`)が出す。

### 手の置き場所を直す方法(`app/src/features/avatar/motion/armPoses.ts`)

座標は体の向き `[x, u, f]`(x = キャラの左が +、u = 上、f = 前)。長さの単位は肩幅(左右の上腕の付け根の距離)。

| 表 | 中身 | よくある直し方 |
|---|---|---|
| `FOLDED` | 待機(手を前で組む)。基準は腰の骨。右手が下、左手が上 | 手が服に埋もれる → `at` の f(3つ目)を増やす / 手の位置が高い・低い → u(2つ目) |
| `THINKING` | 考え中。右手は頭の骨から顎の下へ、左手は右肘の下 | 拳が顎に届かない → 右手の `at` の u を上げる(-0.58 → -0.5) |
| `WORRIED` | 困り(エラー)。胸の前で両手を合わせる | ― |
| `DOWN` | 腕を下ろす(歯車の「待機ポーズ」で選べる) | ― |
| `shifted(...)` | 聞いている・話し中・うとうと・居眠りは、組んだ手を少し動かした形 | ― |

指の形は `motion/hands.ts` の `HAND_SHAPES`(関節ごとの曲げ。ラジアン)。手が目標へ寄る速さは `motion/armRig.ts` の `HAND_RATE`(4)・`FINGER_RATE`(6)。

### 待機中の生きている感じ(PR2。`motion/idleLife.ts`・`gaze.ts`・`blink.ts`)

| 値 | 今 | 中身 | 直し方 |
|---|---|---|---|
| `IDLE_ACTION_GAP` | 30〜90 秒 | ときどきの仕草の間隔 | 多すぎる → 上げる。歯車でオフにもできる |
| `CHOICES` | 待機: 髪・エプロン・組み直し / 高揚: 組み直し多め / うとうと: あくび・伸び | 状態ごとに選ぶ仕草と重み | 嫌な仕草は表から外す |
| `HAIR`・`APRON`・`REFOLD`・`YAWN`・`STRETCH` | ― | 仕草ごとの手の目標と時刻 | 手が顔に埋まる・届かない → `at` を直す。試験パネル(ダブルクリック)の「ときどきの仕草」で、間隔を待たずに試せる |
| `WEIGHT_SHIFT` | 20〜40 秒、腰 0.035 ラジアン | 重心移動の間隔と腰の傾き | 揺れて見える → hipsZ を下げる |
| `SACCADE`(gaze.ts) | x 0.05 / y 0.035 | 目の細かい動きの大きさ | きょろきょろして見える → 下げる |

### 会話の仕草(PR3。`motion/gestures.ts`)

8 種: お辞儀(bow)・うなずき(nod)・首かしげ(tilt)・胸に手(hand_chest)・口元に手(hand_mouth)・考える(think)・手で示す(present)・手を振る(wave)。
どの文で出すかはコアが決める(下の PR4)。手の位置は歯車 →「仕草を試す」か、試験パネルの「会話の仕草」で、会話をせずに確かめられる。

| 値 | 今 | 中身 | 直し方 |
|---|---|---|---|
| `BOW`・`HAND_CHEST` などの表 | ― | 仕草ごとの手の目標・体幹の傾き・時刻 | 手が顔や服に埋もれる → `at` を直す。お辞儀が深すぎる → `BOW` の spineX(0.26 ≒ 15 度) |
| `GESTURE_PER_TURN` | 2 | 1 ターンに出す上限 | 多い → 1 |
| `GESTURE_GAP_SEC` | 4 秒 | 仕草どうしの間隔 | せわしない → 上げる |
| `GUESS_RATE` | 控えめ 0.4 / ふつう 0.7 / 多め 1 | 言葉からの推測で来た仕草を出す割合(タグは間引かない) | 歯車の「会話の仕草の量」で選ぶ。割合そのものはここ |

### コアが文ごとに仕草を選ぶ(PR4。`core/sentinel_core/gesture.py`)

表情と同じく、モデルが書いた仕草タグ(`[bow]` など)があればそれに従い、無ければ文の言葉から推測する。
タグは次の 1 文にだけ付く(表情のように持ち越さない)。声があるときは声の文に付けて話し始めに動き、声が無いときは文が閉じたときに動く。
出すかどうかは上の門番(`GestureGate`)が決めるので、コアは選ぶだけ。

| 値 | 今 | 中身 | 直し方 |
|---|---|---|---|
| `DEFAULT_CUES`(gesture.py) | 例: お辞儀 =「^おかえりなさい」「かしこまりました」、首かしげ =「でしょうか$」「ですか？」 | 言葉からの推測の手がかり。上の仕草から順に見て最初に当たったものを採る。`^` は文の頭だけ、末尾の `$` は文の終わりだけ | 場違いな仕草が出る → その言葉を外すか `^` を付ける。どの言葉で選んだかはコアのログ(DEBUG)に「仕草 bow(guess ^おかえりなさい)」の形で出る |
| `motion.ask_llm_for_tags`(config.yaml) | false | 仕草タグの書き方をシステムプロンプトに足すか | 評価セットで口調が崩れないと確かめてから true。オフでも推測で仕草は出る |
| Pack の `motion:`(character.yaml) | 書かない = 標準 | `gestures:` 使う仕草の一覧、`cues:` 仕草ごとの手がかりの置き換え(雛形 `character_pack_template/character.yaml` に例) | 元気なキャラは手を振る言葉を増やす、など。知らない仕草名を書くと不正 Pack になって理由が出る |

声があるときは、文の切れ目のうなずきの代わりに仕草が出る(仕草が門番で止められた文だけ、今までどおりうなずく)。

### モーションファイル(PR5。`motion/clips.ts`・`motion/clipMap.ts`・`src-tauri/src/motions.rs`)

歯車 → アバター →「モーションフォルダ」で、.vrma(VRM アニメーション)か Mixamo の .fbx を置いたフォルダを選ぶ。
フォルダは git の外(例: `persona_private\motions\`)。CI は .vrma・.fbx が追跡されていたら落とす。

- ファイル名を仕草の名前にすると、その仕草の代わりに再生する: `bow.vrma`・`wave.fbx`。待機ポーズは `idle.vrma`(繰り返し)。
  ときどきの仕草(`hair`・`apron`・`refold`・`yawn`・`stretch`)も置き換えられる
- 名前を変えたくないときは、同じフォルダの `motions.yaml` に 1 行ずつ「`bow: お辞儀.vrma`」と書く(`#` から後ろはメモ)
- 同じ名前の .vrma と .fbx があれば .vrma を使う。Mixamo は「Without Skin」でダウンロードすると軽い
- どのファイルがどの仕草に使われるかは歯車の一覧に、読めたかどうかはアバターの試験パネル(ダブルクリック)の「モーションファイル」に出る
- フォルダの中身を入れ替えたら、歯車で「解除」→ 選び直すか、アプリを起動し直す(フォルダは見張っていない)
- 使うのは骨の回転だけ。腰の位置・表情・視線の動きは捨てる(窓の中で体が動かないように。表情と視線は今までどおり)
- 待機ポーズのファイルは、待機・聞いている・話し中・高揚・うとうとの間だけ出す。考え中・困り・居眠りは手続きの姿勢(顎に手など)に戻る

| 値 | 今 | 中身 | 直し方 |
|---|---|---|---|
| `CLIP_FADE_IN`・`CLIP_FADE_OUT` | 0.3 秒・0.4 秒 | 1 回だけの仕草の入りと抜け | 入りがカクッとする → 上げる |
| `CLIP_KEEP` | 頭・首 0.7、胸 0.85 | クリップをどのくらい強く当てるか。残りは視線と呼吸 | クリップの頭の動きを生かしたい → 1 に近づける |
| `BASE_RATE` | 6 | 待機ポーズのファイルを出し入れする速さ | 状態が変わったとき手がパッと動く → 下げる |

開発サーバーで試すときは、`app\.env.local` に `SENTINEL_AVATAR_MOTIONS=C:/path/to/motions` を書く(/__avatar/motions/ で返す)。

VRM 0.x では骨の x・z 回転の向きが 1.0 と逆なので、`avatarStage.ts` の `axisSign` を掛けて当てている
(PR2 で直した。それまでは VRM 0.x のぱぺこで、居眠り・うなずきの頭が逆向き = 上を向いていた)。

### 条件がそろったら見直す

- 本番のアバター(ミルティナ・自作)に替えたら、待機・考え中を見て `FOLDED`・`THINKING` の位置を合わせる。袖やスカートが大きいモデルは手を前へ
- 手がどうしてもめり込むときは、歯車 → アバター → 待機ポーズ「腕を下ろす」で前の姿勢に戻せる

## アバターの舞台(ADR 0122。PR1 = 照明と FPS 上限、PR2 = カメラ、PR3 = 部屋モードと単色・画像、PR4 = HDRI と glTF 部屋)

設計: Claude Doc「ADR 0122 アバター窓の照明・カメラ・背景 設計案 v0.1」。アバター窓を照明・カメラ・背景を持つ小さな 3D 空間にする。
2026-12-08 に悠斗が決定: 背景は**透明モードと部屋モードの切り替え**、FPS の上限は歯車で選べて**既定 45**。

毎日触る値は歯車 → アバター →「照明と描画」(照明・足元の影・FPS の上限)。試験パネル(アバターをダブルクリック)の「描画」に、
いまの FPS・三角形・テクスチャの数が出るので、重くなっていないかはそこで見る。

### 照明のプリセット(`app/src/features/avatar/scene/lighting.ts` の `TIME_PRESETS`)

| 値 | 意味 | こうなったら |
|---|---|---|
| `keyIntensity` | 主光源の明るさ(昼 3.0。前の固定値は π) | 全体が白飛び → 下げる / 暗い → 上げる |
| `keyAzimuth` / `keyElevation` | 主光源の左右(度、+ が右)と高さ(度) | 顔の影が濃すぎる → 方位を 0 に近づける |
| `keyKelvin` | 色味(K)。低いほど橙 | 夕・夜が橙すぎる(MToon は色がよく乗る)→ 上げる。2700K は橙が強すぎたので夕 3800K・夜 4200K にした |
| `ambientIntensity` / `skyColor` / `groundColor` | 環境光(空と床の 2 色) | 影の側が黒すぎる → 上げる |
| `LIGHT_FLOOR` | どの設定でもこれより暗くしない下限 | 夜に顔が見えない → 上げる |
| `SCHEDULE` / `BLEND_MINUTES` | 朝 6 時・昼 10 時・夕 16 時・夜 19 時、境目の前後 30 分で混ぜる | 季節で日の入りが変わって合わない → 時刻を直す |

時計連動の光は 30 秒ごとに計算し直す(`avatarStage.ts` の `updateLighting`)。

### 描画の歯止め(`app/src/features/avatar/scene/renderBudget.ts`)

| 値 | 今 | 意味 | こうなったら |
|---|---|---|---|
| 歯車「FPS の上限」 | 45 | 状態ごとの FPS(`avatarStage.ts` の `FPS`)と比べて小さいほうで描く | **PC を買い替えたら 60 にする**。返事が遅いときは 30 に下げて比べる |
| `MAX_PIXEL_RATIO` | 1.5 | 高 DPI の画面で描く解像度の倍率の上限 | 4K 画面で縁がぼやける → 2 に / 重い → 1 に |
| `HIT_ALPHA` | 120(/255) | クリック透過で「体の上」とみなす不透明度 | 髪の先がクリックできない → 下げる。ただし `SHADOW_MAX_OPACITY`×255 より上に保つ(影で当たらないように) |
| `SHADOW_MAX_OPACITY` | 0.32 | 足元の丸影の中心の濃さ | 影が薄い → 上げる(`HIT_ALPHA` も一緒に) |

居眠り(10)・うとうと(15)・窓が隠れている(描かない)の下げ方は ADR 0114 のまま。

### カメラ(PR2。`app/src/features/avatar/scene/camera.ts`・`useCameraControl.ts`)

操作: アバターの上でホイール = 寄る・引く / Ctrl+左ドラッグ = 周りを回る / 右クリック → 全身・胸から上・顔・正面に戻す。
歯車の「カメラ」でも構図を選べる。回した向きと寄りは設定(`avatarCameraView`)に保存され、次に起動しても同じ見え方になる。

| 値 | 今 | 意味 | こうなったら |
|---|---|---|---|
| `FRAMES` の `bottom` / `top` | 全身 = 足元 -0.06m〜頭 +0.14m、胸から上 = 胸 -0.2m〜頭 +0.2m、顔 = 首 -0.08m〜頭 +0.2m | 構図ごとに映す範囲(骨の高さから) | 大きな髪飾り・帽子が切れる → `top` を上げる |
| `FRAMES` の `room` | 0.2 / 0.26 / 0.26 | 画面の上に空ける割合(吹き出しのため) | 吹き出しが顔に重なる → 上げる |
| `VIEW_LIMITS` | 左右 ±70 度・上下 -10〜30 度・寄り 0.6〜1.6 倍 | 回せる範囲 | もっと横から見たい → `yaw` を上げる(後ろ姿は髪の裏などが粗いことがある) |
| `DEG_PER_PX` | 0.35 | ドラッグ 1px で回す角度 | 回りすぎる → 下げる |
| `wheelView` の 0.0012 | — | ホイールの寄りの手応え | 寄りすぎる → 下げる |
| `AvatarApp.tsx` の `BUBBLE_MIN_ROOM` | 110px | 頭の上にこれだけ空いていないと、吹き出しを窓の上に固定する | 寄ったとき吹き出しが窓からはみ出す → 上げる |

吹き出しは頭のてっぺん(頭の骨 +0.14m)を画面に写した位置の上に出す(`avatarStage.ts` の `reportHeadTop`。2px 以上動いたときだけ知らせる)。
開発用ページ(ブラウザ)も OrbitControls をやめて、デスクトップと同じ操作(ホイール・Ctrl+ドラッグ)にした。

### 背景(PR3。`scene/background.ts`・`scene/stageBackground.ts`・`useRoomBackground.ts`・`src-tauri/src/room.rs`)

歯車 →「背景」または右クリック →「背景: 透明 / 部屋」。部屋モードの中身は単色・グラデーション・画像(PR4 で HDRI と glTF の部屋)。

- 部屋モードではクリック透過しない。背景をつかむと窓が動き、体の上なら今までどおり触れる・撫でる
- 窓の大きさは透明モードと部屋モードで別に覚える(`layout.rs` の `avatar_other_size`。切り替えるときに入れ替え、右下の角は動かさない)。
  部屋モードは右下の角をつまんで大きさを変えられる。初めは 480×560(`ROOM_DEFAULT_SIZE`)
- 背景の画像は git の外に置く(おすすめ: `persona_private\backgrounds\`)。CI で .hdr・.exr・.glb を止めている(.png・.jpg は UI で使うので止めていない)

| 値 | 今 | 意味 | こうなったら |
|---|---|---|---|
| `MAX_IMAGE_SIDE`(background.ts) | 2048px | 背景の画像の長い辺の上限。超えたら縮めてから GPU へ | 4K 画面で背景がぼやける → 3072 に(VRAM を少し多く使う) |
| `MAX_BYTES`(room.rs) | 64MB | 読む画像ファイルの大きさの上限 | 大きな写真が読めない → 上げる |
| `DEFAULT_ROOM_COLORS` | #dfe6f0 → #8e9bb3 | グラデーションの初めの色(Rust の既定値と同じ) | — |
| `backgroundBrightness` の下限 | 0.45 | 夜に背景を暗くする下限(照明の明るさから決める) | 夜の部屋が暗すぎる → 上げる |
| `MAX_HDRI_WIDTH`(background.ts) | 2048px | HDRI(.hdr)の横幅の上限。超えたら画素をまとめて縮める(4K で約 0.4 秒) | 空がぼやける → 4096 に(VRAM 約 4 倍) |
| `MAX_ROOM_TRIANGLES`(background.ts) | 30 万 | glTF の部屋の三角形の上限。超えたら読まずに歯車に理由を出す | 買い替え後 → 上げる |
| `MAX_ROOM_TEXTURE_BYTES`(background.ts) | 256MB | glTF の部屋のテクスチャの合計(GPU に載せたときの大きさ) | VRAM 8GB のうちに収めるため。買い替え後 → 上げる |
| `MAX_BYTES`(room.rs、PR4 で変更) | 128MB | 読む背景ファイル(画像・.hdr・.glb)の上限 | 大きな部屋が読めない → 上げる |

PR4 の HDRI と glTF の部屋:

- 歯車 →「背景」→「ファイル」で .png・.jpg・.webp・.hdr・.glb のどれかを選ぶ。拡張子で種類が決まる
- HDRI は空として後ろに出し、上半分・下半分の平均の色を環境光の空・床の色にする(MToon は映り込みを使わないので、雰囲気は環境光で出す)。
  明るさは照明のプリセットのまま。.exr はまだ読めない(FUTURE_IDEAS)
- glTF の部屋(.glb 1 ファイル。外部ファイルを参照する .gltf は不可)は、中に `avatar_spot` という名前の空のノードを置くと、
  そこがアバターの足元、その向き(+Z)がアバターの正面になる。無ければ部屋の原点に立つ。部屋の後ろはグラデーションの色
- 部屋の明かりは部屋に入っていても使わず、アバターと同じ照明で照らす(時間帯の変化をそろえるため)

試験パネルの「描画」に「1 フレームの計算」(TypeScript の計算)と「描く命令」(three.js が GPU へ渡すまで)の時間も出る。
headless Chromium(ソフトウェア描画)での目安は、計算 0.6ms・描く命令 1.4ms。45FPS の持ち時間(約 22ms)よりずっと小さいので、
重さは TypeScript ではなく GPU 側(三角形の数・画素の数)で決まる(2026-12-08 に悠斗が「Rust にすれば速いか」と聞いた件の答え)。

### 条件がそろったら見直す

- PC を買い替えたら FPS の上限を 60 に、本物の影(シャドウマップ)を FUTURE_IDEAS から検討する
- 本番のアバター(ミルティナ・自作)に替えたら、朝昼夕夜を見て明るさ・色味を合わせる
- アバター窓を出したまま `scripts/bench_chat.py` で返事の速さを測り、出さないときと差が大きければ「考え中は 15 FPS」を足す

## 声かけ(ADR 0124。エヴァから話しかける。PR1 = 見回り・黙る決まり・記録、PR2〜 で様子・言葉づくり・リマインダー)

設計: Claude Doc「エヴァから話しかける機能 設計書 v0.1」。いつ話すかはコードの決まりで決め、LLM は言葉を作るときだけ使う。
2026-12-13 に悠斗が決定: 論点はすべて推奨案、**静かな時間帯は 0:00〜8:00**。

毎日触る値(量・静かな時間帯・全画面で黙る・きっかけごとのオンオフ・「あとで」の長さ)は歯車 → 声かけ。
同じ画面に、待っているリマインダーの一覧(消せる)と「声かけを試す」がある。なぜ今黙っているかは `GET /v1/proactive` の `reason` で見る
(off / quiet_hours / after_chat / snoozed / fullscreen / away / hidden / interval / daily_max / muted / busy / no_trigger)。

### 調整値(config.yaml の `proactive:`。正は `core/sentinel_core/settings.py`)

| 値 | 初期値 | 意味 | こう感じたら |
|---|---|---|---|
| `tick_seconds` | 30 | 見回りの間隔(秒)。0 で声かけの係を止める | 戻ってきてから「おかえり」まで遅い → 15 |
| `after_chat_quiet_min` | 10 | 会話のあと黙る分数 | 話し終えてすぐ話しかけられる → 20 |
| `away_min` | 5 | 操作がこれだけ無ければ「席を外している」 | 動画を見ているだけで「いない」扱い → 10 |
| `welcome_back_min` | 30 | これ以上離れていたら「おかえり」 | トイレのたびに言われる → 60 |
| `long_work_min` | 90 | これだけ続けて作業したら休憩の声かけ | 休憩をもっと早くすすめてほしい → 60 |
| `day_end_lead_min` | 30 | 静かな時間帯に入るこの分数前から「そろそろお休みに」 | もっと早めに → 60 |
| `ignore_wait_min` | 5 | 声かけのあとこの分数返事がなければ「無視」 | 返事が遅いだけで無視扱い → 10 |
| `backoff_max` | 4 | 無視が続いたとき、間隔を何倍まで延ばすか | 無視しても話しかけてくる → 8 |
| `compose_timeout_s` | 15 | 言葉づくり(LLM。PR3)を待つ秒数。過ぎたら決まったセリフ | 決まったセリフばかり → 25 |
| `max_chars` | 80 | 声かけ1回の長さの上限(文字) | |
| `presence_stale_min` | 3 | シェルからの様子がこれだけ届かなければ「分からない」 | |

マスターの様子は、チャット窓が 30 秒ごとにシェルの `get_presence`(`app/src-tauri/src/presence.rs`)を呼び、コアの
`POST /v1/presence` へ送る(PR2)。送るのは「最後の操作からの秒数・前の窓が全画面か・アバター窓が見えているか」だけ。
全画面の判定は「前の窓がそのモニターをまるごと覆っている」こと。ボーダーレスの窓のゲームも全画面に入る。

言葉づくり(PR3。`proactive/composer.py`): 話すと決めたときだけ、触れ合いの一言と同じ `ChatService.quick_line` で
1〜2文を作る。`compose_timeout_s` 秒で返らない・`max_chars` 字を超える・「マスター」2回・太字や箇条書き・合図の繰り返し、
のどれかなら決まったセリフにする。どちらを使ったかは `proactive_logs.source`(llm / fixed)に残るので、
fixed ばかりなら `GET /v1/proactive` の recent で確かめ、合図の文(`proactive_cue`)か調整値を見直す。
吹き出しには「返事する」(チャットを開く)と「あとで」(しばらく黙る)が出て、2分で消える(`PROACTIVE_BUBBLE_MS`)。

記憶と気持ちのきっかけ(PR4。`proactive/triggers.py`): 記憶の予定・約束(category plan / promise)の期限が
今日なら朝から「お忘れなく」、明日なら 18 時(`PLAN_EVE_HOUR`)から、昨日だったものは今日「いかがでしたか」。
期限の無い予定は拾えない(記憶づくりが日付を付けたものだけ)。気持ちは、さみしさ・好奇心が 0.4(`FEELING_MIN`)以上で、
最後に話してから 3 時間(`FEELING_GAP_HOURS`)たったとき。声かけが無視されると、さみしさを 0.1(`IGNORED_LONELINESS`)だけ起こす。

リマインダー(PR5。`proactive/reminders.py`、DB 版24 `reminders`): 振り分け役が「明日7時に起こして」「15時に教えて」から
道具 `system.set_reminder` を選ぶ。日は 今日 / 明日 / 明後日 だけ受け取り、省けば「過ぎていれば明日」。コアを閉じていても残り、
閉じていた間に過ぎたものは次の起動で「お時間を過ぎておりました」と知らせる(10分以上遅れたとき。`REMINDER_LATE_MIN`)。
リマインダーは静かな時間帯・会話の直後・全画面でも鳴る。アバター窓を隠しているときは、リマインダーと予定だけ Windows の通知でも出す
(`tauri-plugin-notification`。初回は Windows が通知の許可を聞くことがある)。

量の段階(`proactive/config.py` の `VOLUMES`): 控えめ 120分・1日3回 / ふつう 60分・6回 / 多め 30分・12回 / 切る。
決まったセリフは `proactive/lines.py`。キャラ Pack の `character.yaml` の `lines:` に同じ鍵(`proactive_day_start` など)で書けば上書きできる。

## 声で話す(ADR 0125。音声入力。PR1 = 土台と計測、PR2 = コアで聞く流れ、PR3〜 でキー・画面)

設計: Claude Doc「音声入力(STT)設計書 v0.1」。2026-12-14 に悠斗が決定: 推奨8点すべて、「ずっと聞く」は将来の拡張。
進め方: **PR ごとにマージ → Windows 実機テスト → 次の PR**。

### 入れ方とモデルの比べ方(PR1)

1. `core\.venv\Scripts\python.exe scripts\setup_stt.py --all`
   (sherpa-onnx・numpy・sounddevice を pip で入れ、silero_vad と3つのモデルを {APP_DATA}\sentinel\stt\ へ。約 1.6GB。
   最後に各モデルが見本の日本語を聞き取って表示する)
2. `core\.venv\Scripts\python.exe scripts\bench_stt.py record`(12文を読み上げて録音。Enter で開始・停止)
3. アプリと Ollama を起動したまま `core\.venv\Scripts\python.exe scripts\bench_stt.py run --detail`
4. 表の結果で config の `stt.model` を決める。目安は **CER 10% 以下・1文の平均 1.0秒以下**
- 録音は {APP_DATA}\sentinel\stt\bench\ に残る(自分の声なので git にもネットにも出さない)。言い間違えたら同じ場所の refs.tsv を直す
- `GET /v1/stt` で入っているか・読み込み済みか、`POST /v1/stt/transcribe`(本文に WAV)で1つ聞き取らせられる
- Qwen3-ASR 1.7B は sherpa-onnx 公式の GitHub 配布が無い。Hugging Face などの sherpa-onnx 用 int8 版を
  `stt\models\sherpa-onnx-qwen3-asr-1.7B-int8\` に置く(中身は conv_frontend.onnx・encoder.int8.onnx・decoder.int8.onnx・tokenizer\)

クラウドの CPU 4つでの参考(2026-12-14、見本の5秒の文): qwen3-asr-0.6b 1.1秒・RAM +1.4GB、whisper-turbo 1.5秒・+1.9GB、
sense-voice 0.1秒・+0.4GB(正確さは落ちる)。i5-14400F ではもっと速い見込み。

### マイクで聞く流れ(PR2。`stt/listener.py`・`stt/mic.py`・`stt/detector.py`)

- 試す: `core\.venv\Scripts\python.exe scripts\bench_stt.py listen`(Enter で聞き始め、黙ると自動で終わって文字が出る。チャットには送らない)
- API: `POST /v1/stt/listen`(`{"mode": "toggle" | "hold"}`)→ `POST /v1/stt/listen/stop`(長押しを離した)/ `cancel`。`GET /v1/stt/devices` でマイクの一覧
- WS `{"type": "stt", "state": ...}`: listening → level(0.1秒ごと、0〜1)→ transcribing → text / empty / error → idle(取りやめは `reason: "no_speech"` など)
- 聞き取った文は `ChatService.start_turn` へ。観測ログの timings に `spans.stt`(聞き取りの ms)・`input: "voice"`・`stt.end`(silence / stopped / max_seconds)が入る
- 聞き始めたらモデルを裏で先に読み込む(話している間に読み込みが終わる)。使わずに `keep_loaded_minutes` 過ぎたら外す
- 話し声の見分け(Silero VAD)は、その回で一番大きかった音に合わせて最大30倍まで持ち上げてから見る(マイクの音量が小さい PC のため)
- 音量の目盛り(level)は、その回で一番大きかった音を 1 とした割合。下限 0.001(最大の0.1%)。0.01 だとマイクの音量が小さい PC で振れなかった

### 声で話すキー(PR3。`app/src-tauri/src/hotkeys.rs`(旧 voice_key.rs)・`app/src/features/voice/voiceKey.ts`)

- 既定は **Alt+Q**。使えなければ Ctrl+Alt+Q → Ctrl+Shift+Q。登録は `app/src-tauri/src/hotkeys.rs` にまとめた(ADR 0126。下の「どこでも効くキー」)。環境変数 `SENTINEL_VOICE_HOTKEY` は廃止
- **長く押す** = 押している間だけ聞き、離したら送る。**短く押して離す**(0.4秒未満)= 黙ったら自動で送る。もう一度押しても送る
- 押した時点ではどちらか分からないので、まず hold で聞き始め、短く離したら `POST /v1/stt/listen/mode {"mode":"toggle"}` で切り替える。0.4秒は `voiceKey.ts` の `SHORT_PRESS_MS`(長押しのつもりが短押しになる → 600)
- 押したら**エヴァの声を止める**(画面の再生を止め、コアは `SpeechService.interrupt()` で残りの文を読まずに捨てる)。返事の文字は最後まで出る
- シェルは押す/離すを画面へ知らせるだけ。コアへの指示は画面(チャット窓)が出す

### 画面と歯車(PR4。`app/src/features/voice/voiceInput.ts`・`MicStatus.tsx`・`VoiceInputSection.tsx`)

- 入力欄の**マイクのボタン**(押すと聞き始め、黙ると送る。もう一度押すと送る)。モデルが無い・歯車でオフのときは出さない
- 聞いている間は入力欄の上に音量バーと「どうすると送られるか」、アバターの足もとにマイクの印。アバターは「聞いている」姿勢、文字にしている間は「考え中」
- 聞き取った文はチャットにマスターの発言として出る(小さなマイクの印つき)。画面は聞き始めに今の会話の ID を渡し、声の返事を同じ会話に続ける
- アバターの右クリック「声で話す」でも聞き始める(チャット窓が取り次ぐ)
- 歯車「声で話す」: 声で話しかける(オン・オフ)/ マイク / 送る前に確かめる(聞き取った文を入力欄に入れる)/ マイクテスト(チャットへは送らない)。値は DB の kv `stt.*`(`stt/prefs.py`)。マイクは歯車 → config の `stt.mic_device` の順
- マイクの一覧は Windows の既定の仕組み(MME)のものだけ(同じマイクが仕組みごとに何度も並ぶため)
- API: `GET/PATCH /v1/stt/settings`、`POST /v1/stt/listen` に `send`(false = マイクテスト)と `session_id`

### 仕上げ(PR5)

- **声のターンだけ** LLM の system の最後に「聞き違いがあるかも・変なら聞き返す・『テスト』『聞こえますか』には短く答える・読み上げるので短く」を足す(`stt/textfix.py` の `VOICE_SYSTEM_NOTE`)。2026-12-18 の実機で「テストテスト聞こえますか」をエラーの話と受け取ったため。口調が崩れるなら文を短くする
- 話し声が聞こえないまま 1 秒未満でキーを離したら、文字にせず黙って終える(`listener.py` の `TOO_SHORT_S`)。「うまく聞き取れませんでした」が続けて出ないように
- **会話モード**(歯車、初期オフ): 声で話しかけた返事をエヴァが言い終えたら、0.6秒おいて続けて聞く(`voice/conversationFollow.ts` の `AFTER_MS`)。「言い終えた」= 文字が出そろい・読み上げを作り終え(audio_done)・画面の再生が止まった。話さなければ `no_speech_timeout_s`(8秒)で黙って終わる。エヴァの声の余韻を拾うなら `AFTER_MS` を 1000 に
- 聞き違いの直し: `stt.replace`(config.yaml)に `{"では": "エヴァ"}` のような短い言葉は入れない(ほかの文を壊す)。毎回同じに化ける長めの言葉だけ足す

### 調整値(config.yaml の `stt:`。正は `core/sentinel_core/settings.py`)

| 値 | 初期値 | 意味 | こう感じたら |
|---|---|---|---|
| `model` | qwen3-asr-0.6b | 使うモデル(`stt/models.py`) | 計測の結果で決める |
| `device` | cpu | cpu / cuda | PC を買い替えて VRAM に余裕ができたら cuda |
| `threads` | 4 | 聞き取りに使う CPU の数 | 聞き取りが遅い → 6。ゲームなどが重くなる → 2 |
| `vad_threshold` | 0.5 | 「話している」とみなす確からしさ | 雑音で聞き始める → 0.6〜0.7。小声が切れる → 0.4 |
| `end_silence_ms` | 600 | これだけ黙ったら話し終わり | 息つぎで切れる → 800。終わってから送るまで遅い → 450 |
| `max_seconds` | 30 | 1回に聞く長さの上限 | 長く話したい → 60 |
| `no_speech_timeout_s` | 8 | 聞き始めて話さないまま、これだけ過ぎたら取りやめ | 考えてから話したい → 15。0 で取りやめない |
| `mic_device` | null | マイクの番号か名前(null = Windows の既定) | 別のマイクを使う → `bench_stt.py listen` の一覧の番号 |
| `keep_loaded_minutes` | 10 | 使わなければモデルを外す分数 | 毎回の読み込み(数秒)が気になる → 60 |
| `replace` | {} | よく聞き間違える言葉の直し方 `{"エバ": "エヴァ"}` | 名前などが毎回違う字になる → 足す(「例えば」を壊すような短すぎる言葉は避ける) |
| `hotwords` | [] | 出てきやすい言葉(Qwen3-ASR へヒント) | 固有名詞を外す → 足す |
| `drop_phrases` | [] | これだけの聞き取りは送らない | 黙っているのに決まった文が送られる → 足す |

捨てる決まり(`stt/textfix.py`): 空・記号だけ・「えー」「あのー」などだけ・Whisper 系の決まった幻聴(「ご視聴ありがとうございました」など)だけ。
「うん」「はい」は返事なので捨てない。

### 条件がそろったら見直す

- sherpa-onnx を上げたら `setup_stt.py` の「試しに聞き取る」で3モデルとも日本語が出るか確かめる
  (SenseVoice の 2025-09-09 版は日本語を広東語と見分けたので 2024-07-17 版を使っている。Whisper は1秒あたりのトークン上限を 25 に上げている)
- 配布版(sidecar)への同梱は未確認
- 小さすぎる録音は自動で持ち上げる(`stt/audio.py` の `normalize_gain`。最大の5割へ、30倍まで)。2026-12-15 の実機の録音は最大の1%ほどしかなく、文の頭が抜ける主な原因だった。`bench_stt.py record` で「音の大きさ」が5%未満なら、Windows の「設定 → システム → サウンド → 入力」でマイクの音量を上げる
- 採点(`stt/cer.py`)は漢数字を算用数字にそろえてから比べる(「十五分」=「15分」)。英語の読み(SENTINEL / センチネル)は誤りとして数える
- `hotwords` は他の言葉を崩すことがある(見本の文で「持ち合わせ」→「用い合わせ」)。`bench_stt.py run --hotwords エヴァ` とヒントなしの両方で測ってから入れる
- VAD は「最初の話し始め〜最後の話し終わり」を前後 0.3 秒の余白付きで切り出す(`stt/vad.py` の `pad_ms`)。2026-12-15 の実機計測で、余白なしだと「ただいま」などの弱い出だしが欠けた。まだ頭が欠けるなら 500 に

## 起動画面(ADR 0127。PR1 = コアの先読みと進み具合の窓口、PR2 = 起動画面の窓と歯車)

起動したら、コアは裏でエヴァ(LLM のモデルと人格の文、声のモデル)を先に読み込む。
起動画面は `GET /v1/system/startup` を見て、3段階(コア起動 → 記憶 → エヴァ)を進める。

| 設定 | 既定 | 意味 |
|---|---|---|
| `startup.warmup` | true | 起動時に先読みするか。歯車 →「エヴァの行動」で変えたらそちらが優先(kv の `startup.warmup`)。次の起動から効く |
| `startup.offer_skip_after_sec` | 20 | 起動画面が「先に開く」ボタンを出すまでの秒数 |
| `startup.open_after_sec` | 40 | 起動画面が待つのをやめて開くまでの秒数(先読みは裏で続く) |
| `startup.min_show_sec` | 1.2 | 早く終わっても起動画面を見せる最短の秒数(光ってすぐ消えるチラつきを防ぐ) |

- 先読みは「人格の文 + 1文字だけ生成」。会話と同じ口・同じ指定で送るので、Ollama はそのまま最初の返事に使える。
  モデルの指定(Modelfile の num_ctx など)を変えても、会話と先読みは同じものを使うので合わせ直しは要らない
- 効き目の確かめ方: コアのログに `エヴァの先読み: LLM=ok 声=ok 3.2秒` のような1行が出る。
  `python scripts/bench_chat.py report` で、起動直後の1回目の返事の `first_token`(最初の文字が届いた時刻) が、先読みオフのときより短くなっていれば効いている
- Ollama の keep_alive は既定の5分のまま(「返事の速さ」)。起動して5分話さなければモデルは外れ、先読みの効果は消える
- Ollama が起きていなければ待たずに「飛ばした」になる。`start-dev.bat` は Ollama も起動するので、開発中もふつうは先読みが走る
- 評価セットの core モードは先読みしない(ケースごとにコアを起こすので無駄になる)

起動画面の窓(PR2):

- 歯車 →「見た目」→「起動画面を出す」(シェルの設定 `startupSplash`。既定オン)。オフなら今までどおり、すぐアバターとチャットを出す
- 窓は `tauri.conf.json` の `splash`(440×440、枠なし・透明・最前面)。画面は `app/src/features/splash/`、閉じてアバターを出すのは `src-tauri/src/splash.rs`
- 見せ方の決まり(何秒で何を出すか)は `splashFlow.ts` の `decide()` だけにある。コアが起きないと見なすのは配布版 30 秒・開発中 90 秒(`CORE_TIMEOUT_MS`)
- Esc か「先に開く」でいつでも開く。Alt+F4 で閉じても「先に開く」と同じ扱い
- 起動のあいさつは起動画面が終わってから始める(Rust の `splash://finished` を `useSplashFinished` が待つ)。起動画面をオフにしているときは、今までどおりコアにつながった時点で始める
- コアが起きないときの「詳しく見る」は、シェルが覚えているコアの出力の最後の 40 行(`sidecar.rs` の `LOG_TAIL_LINES`)。開発中はコアを別に起動するので、起動のしかたを出す
- ブラウザで見た目だけ確かめる: `cd app; npm run dev` → http://localhost:5173/splash.html(コアを起動すると段階が進む)

## HUD テーマ(ADR 0128。PR1 = テーマの土台・チャット窓・歯車・記憶の窓・左上の声のアイコン、PR2 = アバター窓の吹き出しと声の輪、PR3 = PC の様子のリング、PR4 = アバター窓の浮かぶパネル)

歯車 →「見た目」→「テーマ」で、HUD(既定)といつものを切り替える。HUD のときだけ「HUD の色」「HUD の動き」が出る。
値はシェルの設定(`app/src-tauri/src/settings.rs` の `ui_theme`・`hud_color`・`hud_motion`)が正。

### 色を直す(`app/src/theme/hud.css`)
- HUD の色は `:root[data-theme="hud"]` の変数だけで決まる。琥珀・白は `[data-hud-color="amber"]`・`"white"` の組を直す
- 起動画面(`--splash-*`)とそろえてある。どちらかを変えたら、もう片方も合わせる
- 文字の明るさの差は地 `#05070b` に対して 4.5:1 以上を守る(`--text-dim` は 7:1 ほど)
- 飾り(角の括弧・光)を付ける所は `.approval`・`.keyhelp`・`.settings` だけ。増やすときは「軽さの約束」(ADR 0128)を守る

### 左上の声のアイコン(`app/src/features/chat/voiceCoreMath.ts`・`VoiceCore.tsx`)
| 値 | 今 | 意味 |
|---|---|---|
| `BARS` | 24 | 棒の本数。増やすと細かく波打つが、1 回に書き換える属性も増える |
| `MIN_LEN` / `MAX_LEN` | 1.5 / 8 | 棒の最短・最長(アイコンは 40×40 の座標) |
| `FRAME_MS` | ふつう 33 / 少なめ 66 | 棒を書き換える間隔(ミリ秒) |
| `smoothLevel` の係数 | 上がる 0.5 / 下がる 0.18 | 声の大きさのなめらかさ。下がりを遅くして棒がパタパタしないようにしている |
| `VoicePlayer.level()` の倍率 | 4 | 読み上げの声(rms 0.05〜0.25)がちょうどよく伸びる倍率。声が小さく見えたら上げる |

- 波打つのは「話している」「マイクで聞いている」間だけ。考え中は外の弧が回る(CSS の `.voice-core--thinking`)
- 歯車の「HUD の動き: 止める」か、Windows の「アニメーション効果」オフで、動きはすべて止まる(色だけ変わる)

### アバター窓(PR2。`app/src/features/avatar/avatarHud.css`・`scene/voiceRing.ts`・`VoiceArc.tsx`)
- 吹き出しとメニューの HUD の板は `--paper` 系の変数の差し替えだけ。濃さは `--paper: rgba(5, 10, 16, 0.86)`。壁紙が透けて読みにくければ 0.9 へ
- 角の括弧は背景の線(14px × 2px)。`::after` は吹き出しのしっぽなので使わない

| 値(`scene/voiceRing.ts`) | 今 | 意味 |
|---|---|---|
| `RING_BARS` | 48 | 足元の棒の本数(InstancedMesh 1 つなので、増やしても描く回数は増えない) |
| `RING_RADIUS` | 0.42 m | 輪の半径。足元の影より少し広い |
| `BAR_MAX_H` | 0.09 m | 棒の最長。大きくすると足に重なって見える |
| `RING_MAX_OPACITY` | 0.42 | 輪と棒の濃さの上限。**クリックの当たり(`HIT_ALPHA` 120 / 255)より下に保つ**。上げると輪の上のクリックが下のアプリへ通らなくなる(テストで確かめている) |
| `levelFromMouth` の倍率 | 1.3 | 口の開きを棒の伸びにする倍率 |

- 輪は全身の構図のときだけ。顔・胸から上では窓の下のふちの弧(`VoiceArc.tsx`)に替わる
- 輪の色はテーマの `--accent`(つながらないときは `--warn`)を、テーマを付けた直後に読んで three.js に渡している

### PC の様子のリング(PR3。`core/sentinel_core/vitals.py`・`app/src/features/vitals/`)
チャット窓の上の帯に CPU・RAM・GPU・VRAM の小さなリングと、返事の速さ(t/s)を出す。マウスを乗せると、
エヴァのモデルが GPU に何割載っているかと、最初の字までの秒数が出る。出す・出さないは歯車 →「見た目」→「PC の様子を出す」。
画面はコアの `GET /v1/system/vitals` を読む(窓が隠れている間は読まない)。

| 値(`config.yaml` の `vitals:`) | 今 | 意味 |
|---|---|---|
| `poll_sec` | 2 | 画面が読みに来る間隔(秒)。短くすると数字はなめらかだが、コアの仕事が増える |
| `warn_percent` | 80 | これ以上でリングを琥珀色にする |
| `speed_turns` | 5 | 返事の速さを、直近いくつの返事の**中央値**で出すか(読み込み直しの1回に引っぱられないよう中央値) |
| `gpu` | true | NVIDIA の GPU を読む(`nvidia-ml-py`)。false なら GPU・VRAM は「—」 |
| `min_interval_sec` | 1.0 | この間に何度聞かれても作り直さない(窓が増えても重くならない) |

- **VRAM が赤** = エヴァのモデルが VRAM に載り切らず、一部が CPU で動いている(Ollama の `/api/ps` の `size_vram < size`)。返事が目に見えて遅くなる。ブラウザやゲームを閉じるか、`num_ctx` を下げる(「返事の速さ」の節)
- GPU が「—」のとき: マウスを乗せると理由が出る。「部品が入っていません」なら `core\.venv\Scripts\pip install nvidia-ml-py`(`pip install -e .` でも入る)
- 返事の速さは観測ログ(`turn_logs.timings`)から読む。`t/s` = 出した字の数 ÷ (LLM の最後の字 − 最初の字)

### 浮かぶパネル(PR4。`app/src/features/panels/panelBoard.ts`・`avatar/FloatingPanel.tsx`)
アバターの左下に、調べもの(検索語と出典5件)・道具でしたこと・動いているタイマーの残りを、一度に1枚だけ出す。
出す・出さないは歯車 →「見た目」→「アバターの横に浮かぶパネルを出す」。どれを出すかはチャット窓の `PanelBoard` が決める。

| 値(`panelBoard.ts`) | 今 | 意味 |
|---|---|---|
| `SHOW_MS.searching` | 60 秒 | 調べている札の上限(終わりの知らせが来なくても消す) |
| `SHOW_MS.searchDone` | 20 秒 | 調べ終わって出典を出しておく長さ |
| `SHOW_MS.tool` | 10 秒 | 道具の結果・調べられなかった札の長さ |
| `TIMER_GRACE_MS` | 5 秒 | 時間が来たのに鳴った知らせが来ないタイマー(歯車で止めたなど)を捨てるまでの余裕 |
| 出典の数 | 5 件 | `sources()` の `slice(0, 5)`。窓が小さいので |

- 決まり: 調べもの・道具の結果は新しいものが前のものを置きかえる。タイマーは出来事の札が無い間だけ、いちばん早く鳴るものを出す
- 道具の札の文は、承認カードと同じ道具の決まった文(`render_summary`)。道具が返した中身(ファイルの本文など)は画面へ送らない
- 位置は `avatarHud.css` の `.float-panel`(左下 `bottom: 22%`)。足元の輪と重なるなら `bottom` を上げる
- コアの知らせは WS の `tool_result`(`agent/tool_step.py` の `result_event`)。調べものは今までの `tool_started`・`tool_finished`・`sources` を使う

### 確かめ方
- ブラウザ開発(`npm run dev`)では、アドレスに `?theme=classic`・`?hudColor=amber`・`?hudMotion=off` を付けると、シェルの設定なしで見た目を試せる

## 記憶の Markdown 書き出し(ADR 0130。記憶まわりの調整 設計書 v0.1 の段3)

記憶を1件1ファイルの Markdown にして、フォルダへ書き出す。**片道**で、ファイルを直しても記憶は変わらない。
設定は歯車 → エヴァの行動 → 記憶と知識(書き出し先・夜に自動で書き出すか・今すぐ)。記憶の窓の一覧の右上「…」からも書き出せる。
既定の場所は `ドキュメント\エヴァ\記憶`。場所を選ぶか一度手で書き出すまでは、夜に自動では書き出さない。

| 場所(`core/sentinel_core/memory/export/`) | 今 | 意味 |
|---|---|---|
| `names.py` の `MAX_CHARS` | 40 字 | ファイル名の長さ。深いフォルダで「パスが長すぎる」と言われたら減らす(名前が変わった分は次の回に置きかわる) |
| `settings.py` の `_CLOUD_PREFIXES` | OneDrive・Dropbox など | この名前のフォルダの中なら「クラウドに送られる」と注意する |
| `render.py` の `_RELATION` ほか | | ファイルに書く日本語の言い方。画面(`memoryApi.ts`)と合わせる |

- 書き出すもの: 使っている事実・出来事・人やもの・話題・しまった記憶。忘れた記憶は書かず、前に書いたファイルも消す。古い版は今の版の「以前は」に入れる
- 控え `.sentinel-export.json`(書き出し先に置く)に、書いた中身の指紋がある。今のファイルと違えば「人が直した」とみなし、上書きも削除もしない。元に戻すにはそのファイルを消して書き出し直す
- 記憶の窓で「完全に削除」すると、その場で書き出し直してファイルからも消す(夜の自動を切っていても)。人が直してあったファイルだけは残るので、手で消す
- 「別の記憶データから書き出したファイルがあります」と出たら、DB を作り直した・開発用の DB で動かしているとき。前のファイルを消さないために止めているので、別のフォルダを選ぶ
- 失敗(外付けドライブが外れている・ファイルを他のアプリで開いているなど)は歯車の「前回」に理由が出る。夜の振り返りの残りの手順は続く

## 手元の資料(知識。ADR 0130。記憶まわりの調整 設計書 v0.1 の段4)

選んだフォルダの `.md` / `.txt` を読み、話題に近い所を返事の前に渡して、出典つきで答える。元のファイルには何も書かない。
マスターについての記憶とは表(`knowledge_docs` / `knowledge_chunks` / `knowledge_fts`。DB の版26)も枠も別で、記憶づくりにも整理係にも渡さない。

フォルダと使い方(いつも / 頼んだときだけ / 使わない)は歯車 → エヴァの行動 → 記憶と知識。読んだ中身と、どの返事に渡したかは記憶の窓 →「知識」。
返事ごとの記録は「記録」→「参照履歴」の「手元の資料から」(渡しただけで使わなかった資料も出る。返事の下に出る出典は、使ったものだけ)。

- 読み直すのは、起動の少しあと・夜の振り返り・「今すぐ読み直す」・フォルダを変えたとき。変わったファイルだけ読む
- 読まない所: 隠しフォルダ(`.obsidian` など)、記憶の書き出し先(`.sentinel-export.json` のあるフォルダも)、リンクの先
- フォルダが見つからないとき(外付けドライブなど)は、前に読んだ分を残す。歯車で外すと消える
- 文字コードは UTF-8・Shift_JIS・UTF-16。それ以外は「読めませんでした」と出る
- ネット検索や道具の結果で答えるターンでは渡さない。「メモを調べて」と頼まれて見つかったときは、ネット検索と道具を動かさない
- 埋め込みは記憶と同じモデル(CPU)。返事を作っている間は休む。作れないときは言葉だけで探す

| 値(config.yaml の `knowledge:`) | 初期値 | 意味 | こう感じたら |
|---|---|---|---|
| `max_distance` | 0.45 | 頼まれていないとき、意味の距離がこれ以下の資料だけ使う(話題の言葉が入っていれば +0.1 まで) | 関係ない資料が混ざるなら下げる。聞いても使わないなら上げる |
| `asked_max_distance` | 0.65 | 「メモを見て」と頼まれたときの上限 | 頼んでも「見つからない」と言うなら上げる |
| `context_tokens` | 500 | 渡す資料の上限。渡した分だけ直近の会話を短くする | 答えが資料の途中で切れるなら上げる(num_ctx に注意) |
| `chunk_tokens` | 400 | 塊1つの大きさ。変えると次の読み直しで全部分け直す | `context_tokens` より小さくする |
| `max_files` / `max_total_mb` | 2000 / 20 | 読む量の上限 | 「多すぎる」と出て、減らせないなら上げる |
| `startup_delay_sec` | 90 | 起動してから読み直すまで(秒) | |
| `night_minutes` | 10 | 夜の読み直しの上限(分)。残りは次の読み直しで続ける | |

距離の初期値は**まだ実際の資料で測っていない**。フォルダを読み込んだら次の1行で測り、混ざりものが少なく、見つかる割合が落ちない値にする(LLM は使わず、数字だけが出る)。

```
core\.venv\Scripts\python.exe scripts\knowledge_test.py
```

頼み方の言葉(`_ASKED`)と、話題にしない言葉(`_NOT_TOPIC`)、短い問いを見分ける印(`_HINT`)は `core/sentinel_core/knowledge/lookup.py`。

「メモを見て」と言わないと使わないとき: ①歯車の使い方が「いつも」か ②「参照履歴」に「手元の資料から」が出ているか。出ていなければ `max_distance` を上げる(上の測定で決める)。出ているのに答えに無ければ、返事の側の問題

## 記憶のバックアップ(ADR 0131)

記憶の本体(`sentinel.db`)・読み込んだ人格・設定・学習データの候補・選んだフォルダを、1日1回 ZIP にして別の場所へ写す。
歯車 → エヴァの行動 → バックアップ で、置き場所・自動・一緒に守るフォルダ・今すぐ取る・この日に戻す。
置き場所を決めるまでは自動でも取らない。ZIP は暗号化していない。PC の外へ置くのは、下の「PC の外にも置く」をオンにしたときだけ。

**初めにすること**: 置き場所を決め(記憶と違うディスクがおすすめ)、「一緒に守るフォルダ」に `C:\Myself_Project\AI_Assistant\persona_private` を足し、「今すぐ取る」を押す。

- 取るとき: 夜の振り返りの直後か、前の成功から `min_interval_hours` 時間後。返事を作っている間は待つ。失敗したら1時間後にまた試す
- 名前は `eva-記憶データの印-日時.zip`。この形で、印が同じものだけを「古い分」として消す。残しておきたい回は、名前を変えるか別のフォルダへ移す
- 入れていないもの: LLM・声・聞き取りのモデル、アバターの .vrm、検索の API キー、記憶の Markdown 書き出し

| 値(config.yaml の `backup:`) | 初期値 | 意味 | こう感じたら |
|---|---|---|---|
| `check_minutes` | 10 | 取る時期かを見る間隔(分)。0 で自動を止める | |
| `startup_grace_minutes` | 10 | 起動してからこれだけは取らない | 起動してすぐ閉じる使い方で、いつも取れない → 3 |
| `min_interval_hours` | 20 | 前の成功からこれだけたてば取る | |
| `keep_daily` / `keep_weekly` / `keep_monthly` | 7 / 4 / 12 | 残す数。ほかに直近24時間の分は全部残る | 置き場所がいっぱい → 月ごとを減らす |
| `warn_after_days` | 3 | これより長く取れなければチャット窓で知らせる | 旅行などで外付けを外すことが多い → 7 |
| `extra_max_mb` | 500 | 一緒に守るフォルダ1つの上限(MB)。超えたら入れずに知らせる | |
| `offsite_days` | 7 | PC の外へのコピーを置き直す間隔(日) | |
| `offsite_keep` | 1 | 外に残すコピーの数 | 1つでは心配で、外の空きに余裕がある → 2 |

### PC の外にも置く(ADR 0132。初めはオフ)

バックアップの ZIP を合言葉で暗号化した1ファイル(`eva-….evabackup`)にして、週に1回、選んだフォルダへ置き直す。
火事・盗難・PC ごとの故障への備え。OneDrive のフォルダか、USB メモリを選ぶ。

1. 歯車 → エヴァの行動 → バックアップ →「PC の外にも置く」で、置き場所を選ぶ
2. 合言葉(12文字以上)を決める。**紙などにも控える。なくすと二度と開けない**(作り直す方法は無い)
3. 「週に1回、外にも置く」をオンにし、「今すぐ外にも置く」で1回試す

- 合言葉は Windows の資格情報マネージャーに `sentinel` の `backup_passphrase` として入る。新しい PC には移らないので、全部戻したあとに歯車で入れ直す
- 合言葉を変えると、次に取るときに新しい合言葉で置き直す
- USB メモリが挿さっていなければ、手元のバックアップだけ取り、次の回にまた試す。予定から `warn_after_days` 日過ぎたらチャット窓で知らせる
- 置き場所を変えたとき、前の場所のファイルは残る。要らなければ手で消す
- 完全に削除で「古いバックアップからも消す」を選ぶと、外のコピーも置き直す。ただし OneDrive のごみ箱や以前の版にはしばらく残る(暗号化されたまま)。気になるなら OneDrive の側でも消す

### 前の日の記憶に戻す(記憶だけ)

歯車の「前の日の記憶に戻す」で日を選び、アプリを閉じて開き直す(`start-dev.bat` で動かしているときは、コアの窓も閉じる)。
戻す前の記憶は `data\sentinel.db.before-restore` に1つだけ残り、「戻す前に戻す」で取り消せる。
完全に削除した記憶は、消した印を当て直すので生き返らない。

### 全部戻す(新しい PC・アプリが開けないとき)

1. リポジトリを入れ、`start-dev.bat` が使える状態にする。アプリは閉じておく
2. `core\.venv\Scripts\python.exe scripts\restore_backup.py "D:\エヴァのバックアップ\eva-….zip"`
   - PC の外に置いたコピーから戻すなら、`eva-….evabackup` を渡す。合言葉を聞かれる
3. `persona_private` が元の場所に戻ったら、`cd persona_private\ollama` して `ollama create eva -f Modelfile`
4. 歯車で検索の API キーと、外へのコピーの合言葉を入れ直し、声のモデルを入れ直す(README の手順)
5. アバターの .vrm を選び直す

- 前からあったファイルは消さず、`%LOCALAPPDATA%\sentinel\before-restore-日時` へよける。一緒に守っていたフォルダがもうあるときは、隣に `名前.restored-日時` で置く
- 記憶だけ戻すなら `--memory-only`
- `sentinel.db.broken` ができていたら、壊れていた元の記憶。戻した記憶で困らなければ消してよい

### 条件がそろったら見直す

- 1回分が数 GB になったら、差分で取る方式を考える(ADR 0131)
- 年に1回は、別のフォルダで全部戻す手順を試す(PowerShell で `$env:SENTINEL_DATA_DIR = "D:\戻す練習"` としてから、上の2を実行)

## 夜の振り返り(ADR 0129。夜にその日の会話を読み返し、記憶を片付け、ぶれを測って翌日の申し送りにする)

設計: Claude Doc「夜の振り返り 設計書 v0.1」。2026-12-21 に悠斗が決定: 論点8つすべて推奨案
(人格の文は自動で書き換えない・申し送りは翌日だけ・学習データの候補は1晩10件まで・人が採用したものだけ書き出す)。

毎日触る値(夜に振り返る・申し送りを入れる・候補を貯める・書き出し先・今すぐ振り返る)は歯車 → エヴァの行動 → 夜の振り返り。
結果(夜ごとの手順・ぶれ・エヴァの3行の振り返り)、申し送り(外せる)、人格の文の手直しの提案、学習データの候補(採用・直して採用・却下・書き出し)は
記憶の窓 →「〇〇の様子」→「夜の振り返り」(申し送りも同じタブ)。人格の手直しと学習データの候補は「確認待ち」に出る。今の様子は `GET /v1/reflection`。進み具合は WS `reflection`(status running / paused / done / failed と step)。

いつ始めるか: 就寝時刻〜起床時刻(`affect.bed_time` / `affect.wake_time`。疑似感情の生活リズムと同じ)に、会話も PC の操作も
`idle_minutes` 分無いとき。夜に動けなかった(PC を切っていた)日の分は、翌日 `catchup_idle_minutes` 分空いたときに前の日の分として行う。
話しかけると止まり(記憶づくりと同じ合図)、次に空いたとき済んでいない手順から続ける。手順: 読み返す → 記憶を片付ける
(記憶づくりの積み残し → たまった関係の推測 → 整理係を1回、今日まだなら。推測と整理係は合わせて `memory_minutes` 分まで、推測はその半分まで。残りは次の夜。書き出し先を決めてあれば、Markdown へ書き出し、手元の資料のフォルダを選んであれば最後に読み直す)→ ぶれを測る → ぶれを直す → 学習データの候補 → 今日の振り返り。

ぶれの測り方: 口調ルール(評価セットの `rules.py`。Pack の `character.yaml` の style: と `evals/rules.yaml`)で全部の返事、
手元の審査役(`eval.judge.ollama_model`)で `judge_samples` 件まで、Pack の `evals/cases` の **dev** から `probe_cases` 件の小テスト
(毎晩ずらす。kv `reflection.probe_offset`)。test 分割と道具の軸 F は使わない。評価ケースの無いキャラは小テストなしで、申し送りも試さない。

申し送りは `reflection/notes.py` の `NOTE_TEXTS` にある項目だけ。返事の system では人格の文のすぐ後ろに
「(自分への申し送り。…)」の見出しで入る。ぶれていないのに入っている・効いていないと感じたら、記憶の窓で外す。
学習データは `{書き出し先}/lora_log_YYYYMMDD-HHMMSS.jsonl`(既定の書き出し先は データの場所\training)。
形は main_persona.jsonl と同じで、`source` が log(よい返事)/ log-rewrite(書き直し。`rejected` に元の返事)。
記憶にある人の名前(人・別名)は書き出すときだけ「〇〇」に伏せる。学習に混ぜる前に、もう一度目で確かめる。

### 調整値(config.yaml の `reflection:`。正は `core/sentinel_core/settings.py`)

| 値 | 初期値 | 意味 | こう感じたら |
|---|---|---|---|
| `check_seconds` | 60 | 始めてよいかを見る間隔(秒)。0 で振り返りの係を止める | |
| `idle_minutes` | 30 | 夜、これだけ会話も操作も無ければ始める | 寝る前に少し離れただけで始まる → 60 |
| `catchup_idle_minutes` | 20 | 昼に前の日の分を行う空きの長さ | 昼に GPU を取られて困る → 40 |
| `startup_grace_minutes` | 5 | 起動してからこれだけは始めない | |
| `day_boundary_hour` | 5 | 日の区切り(この時刻より前は前の日) | 朝まで起きていることが多い → 7 |
| `max_minutes` | 40 | 1晩にかける時間の上限(止めて続けた分も足す)。超えたら残りの手順は省く | 毎晩「時間切れで省いた」が出る → 60 |
| `lookback_hours` | 36 | 重い手順(審査・候補)で見る返事の時間の幅 | |
| `llm_timeout_sec` | 120 | LLM 1回を待つ秒数 | |
| `judge_samples` | 20 | 審査役に見せる返事の数の上限 | 夜の時間が足りない → 10 |
| `judge_low_score` | 2 | 審査がこの点以下なら「外れた」 | |
| `probe_cases` | 12 | 小テストのケースの数 | 数字の揺れが大きい → 20(時間は延びる) |
| `drift_rule_rate` | 0.05 | 同じ違反が返事のこの割合を超えたら「ぶれ」 | 申し送りが出すぎる → 0.1 |
| `drift_probe_drop` | 10 | 小テストが7晩の平均よりこの点以上下がったら「ぶれ」 | |
| `drift_judge_count` | 3 | 審査で同じ軸の「外れた」がこの件数以上なら「ぶれ」 | |
| `note_max_lines` / `note_max_tokens` | 3 / 120 | 使う申し送りの行数・トークンの上限 | |
| `note_days` | 3 | 申し送りの期限(日) | |
| `proposal_after_renewals` / `proposal_after_days` | 2 / 7 | この回数延ばした・この日数続いたら手直しを提案 | |
| `lora_good_max` / `lora_rewrite_max` | 5 / 5 | 1晩に作る候補(よい返事 / 書き直し)の上限 | 見るのが大変 → 2 / 2 |
| `lora_context_turns` | 2 | 候補に含める前の会話の往復 | |
| `lora_good_min_score` | 4 | よい返事に選ぶ審査の点の下限 | |
| `diary_max_chars` | 200 | 今日の振り返りの長さの上限(文字) | |

困ったとき: 始まらない → `GET /v1/reflection` の `status.due` と `status.unfinished` を見る(キャラが選ばれていない・歯車で切っている・
起動直後・今日はもう済んだ、のどれか)。毎晩 failed → 記憶の窓の結果の「手順の結果」に出るエラーを見る。

## アバター・素材

- テストモデル(ぱぺこ)は再配布・商用不可。**モデルや素材は git に入れない**(CI で .vrm などを止めている)
- 本番のアバターに替えるときは、ライセンスを先に確認する

## 依存

- `sqlite-vec`(記憶の意味の検索)。配布ビルドでは `scripts/build_sidecar.py` が同梱する。上げたら配布ビルドで記憶の検索が動くか確かめる
- `networkx`(話題のまとまり。段階5)。純 Python。入っていないとき、話題づくりだけを飛ばす(コアは動く)。上げたら配布ビルドで「今すぐ整理する」を押し、グラフの「色: 話題のまとまり」が出るか確かめる
- `vite` は 6 系(2026-11-30 に 5 → 6.4.6。esbuild と vite 自身の開発サーバーの脆弱性対応)。7 系は Node 20.19 以上 / 22.12 以上が要る。8 系はビルドの中身が Rolldown に替わる大きな変更なので、上げるときは別の PR で3つの窓(チャット・アバター・記憶)と配布ビルドを確かめる。`npm audit` は時々見る
- `ddgs`(ネット検索。キー不要の非公式ライブラリ)と `keyring`(Tavily のキーの保存)。配布ビルドでは `scripts/build_sidecar.py` が同梱する。上げたら配布ビルドで「調べて」が通るか、歯車でキーを保存できるか確かめる
- Ollama は embeddinggemma が動く版が必要(`ollama pull embeddinggemma` が通れば OK)
