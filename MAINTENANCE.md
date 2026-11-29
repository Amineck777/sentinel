# 手入れ帳(あとで調整・見直すことの一覧)

動いてはいるが、使いながら値を調整したり、条件がそろったら見直したりするものを集めた一覧。
新しい機能を入れたときに「あとで見直す」ものが出たら、ここに足す。終わったものは消すか「済」にする。

- 設定の値は `{APP_DATA}/sentinel/config.yaml` に書くと既定値より優先される(既定値の一覧は `config/config.default.yaml`)
- `{APP_DATA}` は Windows では `%LOCALAPPDATA%\sentinel`
- 確認用 API は、開発起動(窓1: `core\.venv\Scripts\python.exe scripts\dev.py`)のまま、3つ目の PowerShell から呼ぶ。最初に1回 `$h = @{ "X-Sentinel-Token" = "dev-token" }`

---

## 会話の記憶(ADR 0116、学習ノート 09)

### 調整する値

| 設定(`memory.`) | 今の値 | 何が変わるか | 見直す目安 |
|---|---|---|---|
| `recall_max_distance` | 0.55 | 意味の検索で拾う遠さ。下げると関係の薄い記憶が混ざりにくく、上げると言い換えに届く | 関係ない話を持ち出す → 0.5 前後へ下げる。言い換えで思い出せない → 0.6 へ上げる |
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

- **埋め込みモデルの比較**: 今は embeddinggemma。記憶が数十件たまったら、日本語特化の ruri などと「探したいものが上位に来るか」で比べる。`embed_model` を替えると、埋め込みは自動で作り直される
- **`num_ctx` を上げる**: 今は 8192(エヴァの Modelfile)。VRAM に余裕があるか測って、12000〜16000 へ。上げたら `short_term_tokens` と `recall_tokens` も増やす
- **記憶づくりの指示を直したとき**: `POST /v1/memory/rebuild?confirm=yes` で作り直す(原文は消えない。記憶の窓で直した内容・固定の指定・記憶のグラフ・変更の記録は消える)
- **その時だけの状態の見分け**: `core/sentinel_core/memory/extractor.py` の `_NOW_WORDS` / `_STATE_WORDS`。「今〜している」系の事実が残るようなら言葉を足す
- **評価セットに記憶の問題を足す**: 記憶がたまってから(「前に話した〜を覚えてる?」など)

### 掃除する記憶(記憶の窓の「一覧」で「忘れる」。2026-11-29 から使える)

- 「マスターは疲労を感じている」(その時だけの状態)
- 「アシスタントに『君の名前は?』と尋ねている」(事実ではない)
- 同じ内容の重複(「夕食を軽めにしている」など。PR3 の自動まとめで消えていなければ)

---

## 記憶のグラフ・記憶の窓(ADR 0117、学習ノート 10)

- **変更の記録が増えすぎていないか**: 記憶づくりのたびに「作った」の記録が増える。1年ほど使ったら `mem_revisions` の件数と DB の大きさを見て、古い記憶づくりの「作った」記録をまとめるか決める
- **完全に削除しても版上げの複製に残る**: `{APP_DATA}\data\sentinel.db.bak-v*` には削除前の内容が残る。本当に消したい内容があるときは、複製も手で消す(DB の版を上げるたびに1つ増える)
- **取り消しを断られることが多いとき**: 記憶づくりの「再確認」が同じ列(確かさ)を変えるため。困るようなら、取り消しで比べる列(`core/sentinel_core/memory/graph.py` の `_KEY_FIELDS`・`_SKIP_FIELDS`)を見直す
- **食い違いの突き合わせ**: 起動時にコアの窓に「記憶のグラフを突き合わせて直しました」と出たら、どこかで係を通さずに書いている。原因を探す

## 人格(エヴァ)

- 人格の正は Pack の `persona/system.md`(私的。git に入れない)。直したら `scripts/build_modelfile.py` で Modelfile を作り直し、`scripts/install_pack.py` で Pack を入れ直す
- プロンプトの組み立て方を変えたら `core/sentinel_core/agent/prompts.py` の `PROMPT_VERSION` を上げる(観測ログで前後を比べるため)
- 土台のモデルを替えたら(PC 買い替え後の 26B-A4B など)、記憶と人格の文はそのまま使える。LoRA は作り直し

## 声

- エヴァの声は VOICEVOX「暁記ミタマ」。**公開・配布する前に利用規約を確認し、クレジット「VOICEVOX:暁記ミタマ」を表示する**
- VOICEVOX CORE は 0.17.0 で固定(`scripts/setup_voicevox_core.py`)。上げるときは学習ノート 08 の手順で確かめる

## アバター・素材

- テストモデル(ぱぺこ)は再配布・商用不可。**モデルや素材は git に入れない**(CI で .vrm などを止めている)
- 本番のアバターに替えるときは、ライセンスを先に確認する

## 依存

- `sqlite-vec`(記憶の意味の検索)。配布ビルドでは `scripts/build_sidecar.py` が同梱する。上げたら配布ビルドで記憶の検索が動くか確かめる
- Ollama は embeddinggemma が動く版が必要(`ollama pull embeddinggemma` が通れば OK)
