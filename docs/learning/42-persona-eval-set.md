# 42 人格の一貫性を測る評価セット(PR1:ケース・口調ルール・raw モード・レポート)

## 一言で
人格の文・モデル・設定を変えたあと、**前と同じ質問を流して口調や考え方が崩れていないか**を数字で見る道具を入れた。
採点の主役は LLM ではなく、**機械のルール判定(`check_reply`)とケースごとの期待(`expect`)**。LLM 審査は次の PR で足すが、参考値にとどめる。

## 背景
- 補足資料 §7「人格の一貫性テストは必須。ほかが伸びてもここが落ちる変更は採用しない」の道具が要った。
  今は「話してみて何となく違う気がする」で判断していて、前後を比べられない。
- なぜ LLM に採点させないか(悠斗の判断)
  - E.V.A. 補足資料の「LLM の自己申告だけで採用を決めない」
  - 小さいモデルが自分(や同系統のモデル)を採点すると、甘くなったり、ぶれたりする
  - なので機械で決められるものは機械で決め、LLM 審査は「参考値」として次の PR で足す
- 審査に LLM を使う段になっても、**基本はローカル(Ollama)**。設定で外部 API にも切り替えられるが既定はオフ。
  エヴァの人格の文を外に出さないため(これも悠斗が決めた)
- 用語
  - **ケース**: 質問(会話)と、その返事への期待を1組にしたもの
  - **dev / test**: 調整用と採用判断用の分割(下で説明)
  - **raw モード**: Ollama に人格の文+会話を直接送る方式

## しくみ
```
Pack の evals/cases/*.yaml ─ load_cases ─▶ EvalCase のリスト
Pack の character.yaml(style:) ┐
Pack の evals/rules.yaml        ┴ load_rules ─▶ StyleRules
                                   │
 run_cases:  ケース × --repeat 回 ─▶ chat(Ollama) ─▶ 返事
                                   │ check_reply(口調) + check_expect(期待)
                                   ▼
 RunResult ─▶ evals/runs/ に JSON ─▶ report.render ─▶ Markdown の表
```

ファイル(`core/sentinel_core/evals/`、入口は `scripts/eval_persona.py` の `check` / `run` / `report`):
- `cases.py`: ケースの読み込みと検査。`_KEYS` にない項目はエラーにする(`expcet:` のような書き間違いを黙って無視しない)。
  最後の turn に `assistant` を書くのも禁止(固定すると採点の意味が無い)
- `rules.py`: 口調のルール判定
- `runner.py`: 流して判定する。`OllamaRawChat` が `/api/chat` に1回で送る
- `report.py`: 軸ごとの表・違反の種類・落ちたケースを Markdown に。保存した JSON からも作り直せる

### 設計で決めたこと(判断メモ)

**1. dev と test を分ける。**
test を見ながら人格の文を直すと、test に合わせ込んでしまい点数が当てにならなくなる。
機械学習で学習用と検証用を分けるのと同じ考え。ふだんは dev だけ流し、採用を決めるときだけ `--split test`。

**2. 学習データと同じ発話を評価に使わない。**
`main_persona.jsonl`(LoRA 用の学習データ)にある発話で試すと、「覚えた答え」を測ってしまう。
`check --train` で重なりを探す(`overlap_with_training`)。比べるときは空白と句読点・記号を除く(`_normalize`)ので、
「おはよう!」と「おはよう。」のような違いで見逃さない。

**3. 口調ルールは新しく作らず、既存の `character.yaml` の `style:` を正にした。**
この欄はもともと「文体検査が参照する機械可読ルール」として書いてあった。二重管理を避けるため再利用し、
評価だけの値(長さの上限・呼び方の回数・丁寧語の下限など)は Pack の `evals/rules.yaml` に置く。
ケース側の `rules:` で、そのケースだけ上書きもできる(説明の質問は長くなるので `max_chars` を上げる、など)。

**4. 同じケースを `--repeat` 回流して「ぶれ」を数える。**
一部の回だけ合格するケースは「ぶれた」と数える。
温度による揺れ(たまに崩れる)と、いつも崩れる問題(人格の文の問題)を分けるため。
レポートの「全回合格」「ぶれた」の列がそれ。

**5. 判定の細かい決め。**
- 一人称の違反リストから「オレ」を外した。「オレンジ」と区別できないため(「うち」「自分」も同じ理由)
- コードブロック(```)の中は口調判定から外す(コードの `!` などを違反にしない)。
  ただし**長さはコードも含めて数える**(長いコードを書くこと自体が「短く答える」に反する)
- 4字未満の文(「はい。」)は丁寧かどうか決めにくいので、丁寧語の割合に数えない

**6. エヴァのケースと結果は Pack 側に置き、git に入れない。**
ケースも結果(返事の全文)も私的。置き場は `persona_private/sentinel_pack/eva/evals/`(Pack の中)。
`.gitignore` に `**/evals/runs/` を足した(見本の Pack で試した結果もコミットしないため)。
リポジトリに入るのは見本 `character_pack_template/evals/` だけ。

**7. raw モードは「モデル比較向け」。**
記憶・内面メモ・検索は入らない。人格の文+会話だけを送るので、`gemma4:e4b` と `eva`、LoRA 版などを同じ条件で比べやすい。
コアが実際に組み立てる文を通すのは次の core モード。raw の点数は「ふだんの会話」そのものではない。

**8. core モード(PR2)は「本物のコアを、使い捨てのフォルダで組み立てる」。**
`core/sentinel_core/evals/core_mode.py` の `CoreConversation` が、ケースごとに次をする。

1. 空の一時フォルダを作り、Pack の写し(`evals/` は除く)を `characters/<id>/` に置く
2. ふだんの設定(config.yaml の中身)に `EVAL_OVERRIDES` を重ねる。声・記憶づくり・記憶の整理・意味の検索は切る
3. `create_app` でコアを丸ごと組み立て、起動処理(lifespan)を通す
4. ケースの `state:` の気持ち(`feel`)やホルモン(`pulse`)を、疑似感情の係に起こしておく
5. 1往復ごとに `ChatService.start_turn` → `wait_idle()`(PR2 で足した、返事づくりが終わるまで待つ関数)→ 会話の履歴の最後の返事を読む
6. 終わったら終了処理を呼び、一時フォルダを消す

ケースごとに作り直すのは、気分や会話がケースの間で持ち越されないようにするため(前のケースで「寂しい」を起こすと、次のケースにも残る)。
コアは async で動くが、評価の流れは同期で書きたいので、ケースの間ずっと同じイベントループ(`asyncio.Runner`)を使い、`say()` のたびにそのループで1往復を回している。
起動処理(`__aenter__`)と終了処理(`__aexit__`)を別々の `run()` で呼べるのは、同じループだから。

`--set motion.ask_llm_for_tags=true` のように設定を上書きして流せるので、「設定を変えたら口調が崩れるか」を、本物の設定を変えずに比べられる。

**9. LLM 審査と比べ合い(PR3)。**
`--judge` を付けると、`judge:` の観点があるケースだけ、審査役の LLM に 1〜5 点と理由を付けさせる(`core/sentinel_core/evals/judge.py`)。
点は**合否に入れない**。ルール判定(1)が主で、審査は「ルールでは測れない観点」の参考値という役割分担。
審査役は既定で手元の Ollama(`gemma4:e4b`)。答えの形は Ollama の `format` に JSON Schema を渡して固定し、温度は 0(返事づくりと違い、採点はぶれないほうがよい)。
Claude にも切り替えられるが、人格の文と会話を外部に送るので既定はオフ。SDK(`anthropic`)はコアの必須の依存に入れず、使う人だけ入れる(`pip install anthropic`)。答えの形は `output_config.format` で固定する。

`compare` は、前回と今回の結果(JSON)を共通のケースだけで比べる。口調・呼び方・価値観(A〜C)が下がると ⚠、意見・持続(D・E)は ↓ にとどめる。
D と E は「内面は独立」の更新で**動かしたい**軸なので、下がること自体が悪いとは限らないから。

## やってみる
リポジトリ直下で1行ずつ。`<Pack>` は自分の Pack のフォルダ。手順の正は `MAINTENANCE.md` の「評価セット」節。

```
core\.venv\Scripts\python.exe scripts\eval_persona.py check --pack <Pack>
core\.venv\Scripts\python.exe scripts\eval_persona.py check --pack <Pack> --train <学習データ>\main_persona.jsonl
core\.venv\Scripts\python.exe scripts\eval_persona.py run --pack <Pack> --repeat 3
core\.venv\Scripts\python.exe scripts\eval_persona.py run --pack <Pack> --repeat 3 --label before-xxx
core\.venv\Scripts\python.exe scripts\eval_persona.py run --pack <Pack> --split test
core\.venv\Scripts\python.exe scripts\eval_persona.py run --pack <Pack> --model gemma4:e4b
core\.venv\Scripts\python.exe scripts\eval_persona.py report <結果の.json>
```

- 見本で試すなら `<Pack>` を `character_pack_template` の中身にしたものでよい(結果は `evals/runs/` に出るが gitignore 済み)
- 変更の前後は `--label before-xxx` / `after-xxx` で2回流し、2つの .md を並べて読む(自動の比較は次の次の PR)
- レポートで落ちたケースは、返事を読んで「ルールが厳しすぎる(ケースや `rules.yaml` を直す)」のか「本当に崩れている(人格の文を直す)」のかを**人が決める**
- テストは `core/tests/test_evals.py`

## ハマりどころ

- **`{user: 直すには?}` のように1行で書くと YAML として読めない。** 1行の書き方(`{ }` の中)では「?」「:」が特別な意味を持つ。エヴァのケースを書いていて `check` がトレースバックで止まった。
  対処: 文を `"..."` で囲む。`load_cases` は YAML の誤りをファイル名つきの `CaseError` にして出すようにした。
- **「おはようございます、マスター。」が丁寧語の違反になった。**
  丁寧語の割合を、文末が「です・ます…」で終わるかで見ていた。この文は末尾が「マスター」なので丁寧語に数えられなかった。
  対処: `polite_ratio` の正規表現に、丁寧語の**後ろに呼びかけ(`、マスター`)が付く形**を許す部分を足した(呼び方は `style.second_person` から渡す)。
  教訓: 「文末が〜」の判定は、呼びかけ・「ですか。」「ますね」のような飾りがつくと外れる。`_TAIL` で句読点・かっこ・「かねよ」を許している理由もこれ。
- **「オレ」を禁止リストに入れると「オレンジ」が引っかかる。** 日本語は単語の切れ目がないので、短い一人称は文字列の包含では区別できない。
  区別できないものはリストから外し、必要なら Pack の `rules.yaml` で正規表現にする。
- **コードの中の `!` が違反になる。** 地の文だけ見るようコードブロックを除いてから判定する。でも長さだけはコード込み。
- **動作確認は偽の Ollama で。** `http.server` で `/api/chat` を返す偽物を立てて `run` を通した。
  応答には Content-Length を付けること(ノート 41 の、長さなしの空応答で httpx が固まった件と同じ)。
- **未確認:** Windows 実機での `run`。本物のモデルで、ルールがどのくらい誤判定(厳しすぎ・甘すぎ)するか。
  `polite_ratio_min` などの標準値(0.6 など)が適切かも実機のレポートを見て決める。

## 確認問題
1. 採点を LLM に任せきりにしないのはなぜか。(2つ答える)
2. dev と test を分ける理由は。test を見て人格の文を直すと何が困るか。
3. `check --train` は何を防ぐための検査で、比べるときに何を無視するか。
4. `--repeat` で「ぶれた」を数えると、何と何が分けられるか。
5. 「おはようございます、マスター。」が違反になった原因と、直し方は。
6. raw モードで測れないものは何か。core モードはそれをどうやって測るか。
7. core モードが、ケースごとに一時フォルダとコアを作り直すのはなぜか。
8. LLM 審査の点を合否に入れないのはなぜか。`compare` で A〜C と D・E の印を分けているのはなぜか。
