# 49 ベースモデルを公平に比べる

## 一言で
今の eva(gemma4:e4b)と、eva-26b(gemma4:26b)・eva-q9(qwen3.5:9b)を、**人格の文と設定を同じにして土台だけ替え**、速さ・メモリ・人格の評価で比べる仕組みを作った。
「公平」のために、(1) 評価では Pack の写しの `llm.model` だけを書き換え、(2) 速さの計測ではモデルごとに読み込み中の全モデルを外してから測る。

注意: **実機(Windows)ではまだ一度も測っていない**。速さについての記述は推測で、数字の線も仮。

## 背景
- 人格を伸ばす手段が「人格の文」だけでは頭打ちになるかもしれない。土台を大きく/別系統にしたら伸びるかを、勘でなく数字で見たい
- ただし大きいモデルは 8GB VRAM に入らず、一部が RAM(CPU 側)に逃げて遅くなる(ノート 41 の「GPU に載る割合」の話の続き)
- 比べ方が不公平だと結論が嘘になる。次の3つが不公平の元だった
  1. 人格の文・設定がモデルごとにずれる(手で Modelfile をコピーすると必ずどこかずれる)
  2. 評価でモデルを替えたつもりが、実は替わっていない
  3. 前のモデルが VRAM に残り、次のモデルが CPU に押し出される
- 採用の目安(仮の線。悠斗が設計 v0.1 で OK、1台目の実測を見て直す前提):最初の字 2.5 秒以内かつ e4b の 2 倍以内 / 10 トークン/秒以上 / 読み込み 30 秒以内 / PC のメモリ使用 28GB 以内。評価セット dev は e4b より +5 点などは MAINTENANCE.md「モデルを比べる」の表

## しくみ

```
make_model_variants.py   Modelfile の FROM だけ替える → ollama create eva-26b / eva-q9
        ↓
bench_chat.py models     速さとメモリで足切り(「止める」は次へ進めない)
        ↓
eval_persona.py run --model ...   評価セット(core モード)で人格を比べる
```

### 1. 土台だけ替えた別名を作る(`scripts/make_model_variants.py`)
- `render`: Modelfile の FROM を替える。SYSTEM・MESSAGE・PARAMETER はそのまま。機械的に作るので、ずれるのは土台だけ
- `TEMPLATE`(会話の書式)は**外す**。書式は土台ごとに違い、前の土台のをそのまま使うと壊れるため。外すと土台のものが使われる(エヴァの Modelfile には今は無い)
- `ADAPTER`(LoRA)があると**止める**。LoRA は土台の重みに足す差分なので、別の土台に貼ると壊れた返事になる
  - 持ち越せるもの: 学習データ・人格の文・評価セット・記憶
  - 作り直しになるもの: LoRA だけ。だから **LoRA を作る前にモデルを決める**のが無駄の出ない順番
- `parse_variant`: `--variant 別名=土台` の読み取り。作った Modelfile は元の隣に `Modelfile.<別名>` で残し、元と今の eva には触らない
- 土台が `ollama list` に無ければ `ollama pull` を案内してその別名は飛ばす

### 2. 評価でモデルを替える(`core/sentinel_core/evals/core_mode.py`)
- コアのモデルの決め方は「Pack の `llm.model` > 設定の `llm.chat_model`」(ノート 05)
- だから core モードで `--set llm.chat_model=...` としても、Pack 付きのエヴァでは**効かない**(Pack が勝つ)
- 案は2つあった
  - コアの決め方を変える → ふだんの動きに触れるので見送り
  - **評価が一時フォルダに作る Pack の写しの `character.yaml` だけ書き換える** → 採用
- 実装: `override_pack_model`(写しの llm.model を書き換え)。`core_factory` の `model` 引数 → `CoreConversation` → `_start` で、写した直後に呼ぶ
- `scripts/eval_persona.py` は `--model` を core モードでも許した(`--host` だけ core では不可のまま)。結果の meta に載るモデル名も `--model` を優先
- 写しは書き換え時にコメントが消えるが、ケースが終われば捨てるので構わない
- 元の Pack が一字も変わらないことは `core/tests/test_evals.py` の `test_core_mode_model_override_keeps_persona_and_original_pack` で確認(偽の LLM に渡ったモデル名・人格の文の先頭・元ファイルの中身を見る)

### 3. 速さとメモリを同じ条件で測る(`scripts/bench_chat.py models`)
モデルごとに次を繰り返す。

1. `unload_all`: `ollama ps` に出る全モデルを `keep_alive: 0` で外し、外れるまで最大約 10 秒待つ(前のモデルが VRAM に残ると次が押し出されて不公平)
2. 冷えた1通目(読み込みから。読み込み時間と冷の最初の字)
3. 続けて3通(質問は毎回変える)。**温まった状態は3通の中央値**(1回だけの遅れに引っ張られない)
4. `placement`: `ollama ps` の `size`(全体)と `size_vram`(GPU 側)の差が RAM 側の量。GPU 割合も出る
5. `memory_now`: PC 全体のメモリ・スワップ(psutil があるときだけ。無ければ表で「-」)
6. `summarize_model` で1行にまとめ、`check_bars` が `BAR_*` 定数と比べて ○/×/-(測れなかった) を付け、`render_models` が Markdown の表にする。1台目(eva)が「2倍以内」の基準

- 人格の文は `--pack eva` で Pack から本物と同じ決め方で作る(`system_from_pack`)
- **アプリ(声・アバター)は起動したまま測る**。ふだん VRAM を取り合う状態を見たいから。単独で測ると速く出すぎて、採用の判断を誤る

### なぜ MoE の 26b は「書く速さ」が落ちるのか
- MoE(Mixture of Experts): 中身が多数の専門家(expert)に分かれ、1語ごとに一部だけ使う。26b は1語の計算に使うのは約 4B 分
- 計算量は小さいのに遅くなりうる理由は**メモリ帯域**。専門家の重みが RAM にあると、DDR4-3200 デュアルチャネル(理論約 51GB/s)で読むことになり、GPU の VRAM(数百 GB/s)よりずっと遅い
- つまり表の「RAM 側 GB」が大きいほど、トークン/秒が落ちる見込み(**推測。実測はまだ**)

## やってみる
リポジトリ直下で、Windows PowerShell に1行ずつ(MAINTENANCE.md「モデルを比べる」と同じ)。

```
ollama pull gemma4:26b
ollama pull qwen3.5:9b
core\.venv\Scripts\python.exe scripts\make_model_variants.py --dry-run
core\.venv\Scripts\python.exe scripts\make_model_variants.py
ollama list
core\.venv\Scripts\python.exe scripts\bench_chat.py models eva eva-26b eva-q9 --pack eva
core\.venv\Scripts\python.exe scripts\eval_persona.py run --pack eva --repeat 3 --model eva --label e4b
core\.venv\Scripts\python.exe scripts\eval_persona.py run --pack eva --repeat 3 --model eva-26b --label 26b
core\.venv\Scripts\python.exe scripts\eval_persona.py run --pack eva --repeat 3 --model eva-q9 --label q9
```

- `--dry-run` は Modelfile を書くだけで `ollama create` しない。先に FROM だけ違うことを目で確かめられる
- 評価は 1 コマンドずつ時間がかかる(26b は dev 3 回で 45〜60 分の見込み。推測)。最後は `eval_persona.py compare <e4b の json> <26b の json>`
- テスト(コアの venv で): `core\.venv\Scripts\python.exe -m pytest core\tests\test_model_compare.py core\tests\test_evals.py`

## ハマりどころ
- **`--set llm.chat_model` が効かない**:コアが Pack の `llm.model` を先に見るため。Pack の写しを書き換える方式にした(上の「2」)
- **`ruff format` を scripts/ にかけたら差分が膨らんだ**:scripts は CI の対象外で行の長さの設定が違い、関係ない行まで整形された。元に戻して手で直した。教訓: 対象外のフォルダに自動整形を一括でかけない
- **前のモデルの VRAM 残り**:外さずに続けて測ると、後のモデルほど CPU に押し出されて遅く出る。順番で結果が変わる測り方は不公平
- **LoRA は持ち越せない**:ADAPTER があると変換を止める。止める方が安全(壊れた返事のまま比べると、土台の優劣と区別がつかない)
- 未確認: 実機の数字(表の中身、26b の GPU 割合、スワップの有無)。目安の数字も仮で、1台目の実測を見て直す(直すときは MAINTENANCE.md と `BAR_*` を揃える)

## 確認問題
1. core モードで `--set llm.chat_model=...` ではモデルが替わらないのはなぜか。どこを書き換えて解決したか
2. 元の Pack が書き換わらないのはなぜか。それを確かめるテストは何を見ているか
3. `bench_chat.py models` がモデルごとに全モデルを外す理由は何か。温まった状態を中央値にする理由は
4. 26b は「1語の計算は約 4B 分」なのに書く速さが落ちうるのはなぜか(帯域の話)
5. `make_model_variants.py` が TEMPLATE を外し、ADAPTER で止まる理由は。LoRA を作る前にモデルを決めるのが良い理由は
