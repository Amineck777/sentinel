# 24 API を呼ぶ関数を1つにまとめる(エラーの見え方と循環依存)

## 一言で

フロントには「コアの API を呼ぶ関数」が2つあり、失敗したときの文が画面によって違っていた。
`api()`(`app/src/api/client.ts`)1つにまとめ、どの画面でもコアの説明(日本語)がそのまま出るようにした。
ついでに、記憶の窓の子の画面が親(`MemoryApp.tsx`)を読む循環依存を切った。

## 背景

設計の健康診断(`docs/health/2026-11-30.md`)の M2。

| 関数 | 場所 | 失敗したときの文 |
|---|---|---|
| `api()` | `api/client.ts`(チャット・声・設定) | `409 /affect/reset` |
| `call()` | `features/memory/memoryApi.ts`(記憶の窓) | `汎用モード(キャラなし)には疑似感情がありません` |

中身(fetch・トークンのヘッダ・JSON を返す)はまったく同じで、違うのはエラーの文だけ。
コアは `HTTPException(409, "…")` のように、失敗の理由を日本語で返している。それを見せるのが一番役に立つので、`call()` の方に寄せた。

もう1つは循環依存(A が B を読み、B も A を読む)。記憶の窓の子の画面8つが、エラー文を作る `errText` を親の `MemoryApp.tsx` から読んでいた。
親は子を読むので、ぐるっと回る。実行時の害は無いが、Vite の差し替え(HMR: 保存すると画面だけ入れ替わるしくみ)が不安定になることがある。

## しくみ

```
api/client.ts
 ├ api()        fetch して、失敗したら errorText() の文で Error を投げる
 ├ errorText()  コアのエラー応答 → 1つの文
 └ errText()    catch した値 → 画面に出す文

features/memory/memoryApi.ts
 └ call = api   名前だけ残した別名
```

`errorText()` は応答の形を3つ見分ける。

1. `{detail: "…"}`(`HTTPException`)→ その文
2. `{detail: [{msg}, …]}`(Pydantic の入力の検査に落ちた)→ `msg` を「 / 」でつなぐ。先頭の `Value error, ` は外す
3. 本文が JSON でない・`detail` が無い(コアが落ちている等)→ `コアがエラーを返しました(500 /voice)`

3つ目には状態コードだけでなく**パス**も入れた。前の `api()` は「500 /voice」と、どの呼び出しが落ちたかを出していたので、その情報を失わないため。

### call を消さずに別名にした理由

`call()` は記憶の窓で 26 か所使われている。全部を `api()` に書き換えると、差分が大きくなって「中身は変わっていない」が読み取りにくくなる。
`export const call = api` にしておけば動きは1つになり、名前の置き換えは後でいつでもできる。

### 循環の切り方

`errText` を、画面ではない層(`api/client.ts`)へ移した。子の画面も親も、そこから読む。
型だけの循環(`ItemList.tsx` が `MemoryApp.tsx` の `StatusFilter` 型を読む)は `import type` なので実行時には消えるが、
同じ理由で `memoryApi.ts` へ移した。これで `./MemoryApp` を読むファイルは無くなった。

## やってみる

```powershell
cd app; npm test
```

`src/api/client.test.ts` が、`errorText` の4つの形、`api()` の成功と失敗、`errText` を確かめる。

```powershell
cd app; Select-String -Path src\features\memory\*.tsx -Pattern '"./MemoryApp"'
```

何も出なければ、親を読む子は無い。

## ハマりどころ

- **文の中身に頼る呼び出し側がいないか。** エラー文が変わるので、「`409` で始まるなら…」のように文を見て分岐している所があると壊れる。
  `grep` で `40x`・`50x`・`message.includes` を探し、該当はコメント1行(`AffectResetSection.tsx`)だけだと確かめてから変えた
- **テストは Node で動く。** Vitest の設定(`app/vitest.config.ts`)は DOM の無い Node 環境。`fetch` は `vi.stubGlobal("fetch", …)` で偽物に差し替え、
  応答は Node 22 にある `Response` をそのまま使った。終わったら `vi.unstubAllGlobals()` で戻す
- **`String(e)` と `errText(e)` は違う。** `String(new Error("x"))` は `Error: x` になる。声の設定(`useVoice.ts`)はまだ `String(e)` なので、先頭に `Error: ` が付く。今回は触っていない

## 確認問題

1. `api()` と `call()` は、何が同じで何が違っていたか
2. コアが落ちていて本文が JSON でないとき、エラー文はどうなるか。パスを入れたのはなぜか
3. `call()` を消さずに `api` の別名にしたのはなぜか
4. 子の画面が親の `errText` を読む循環を、どうやって切ったか
5. エラー文の形を変える前に、何を確かめたか
