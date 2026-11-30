# 20. フロントに単体テストを入れる(Vitest)

## 一言で

画面を描かない「計算だけの部品」から、Vitest でテストを書き始めた。`cd app; npm test` で 1 秒もかからずに回り、CI でも毎回確かめる。

## 背景

2026-11-30 の設計の健康診断(`docs/health/2026-11-30.md` の H3)で、フロント(約 6,800 行)のテストが 0 件だと分かった。
コアは 287 件・網羅率 93% あるので、記憶や感情を大きく直しても壊れたらすぐ分かる。ところがアバターや記憶の窓は、
直したあと Windows で目で見て確かめるしかなかった。リファクタリング(`avatarStage.ts` を分ける、API の呼び出しをまとめる)や
UI の手直しの前に、安全網を張っておく。

## しくみ

### どの部品から書くか

テストしやすい順に選んだ。three.js(WebGL)や Tauri の窓は Node の上では動かないので、まだ対象にしない。

| 部品 | 何を確かめるか | テスト |
|---|---|---|
| `src/features/avatar/lipsync.ts` | 文字 → 口の形(きゃ = 1拍、ん・っ は閉じる、漢字は仮の母音)、拍の時間割り、毎フレームの重み | `lipsync.test.ts` |
| `src/features/memory/timeline.ts` | 期間の帯(月ごと / 10 年を超えたら年ごと)、期間に「本当だった」記憶の選び方 | `timeline.test.ts` |
| `src/features/memory/graphModel.ts` | 点と線の色・太さ・矢印、推測を確かめたときの見た目、まわりの点の集め方 | `graphModel.test.ts` |
| `src/features/avatar/avatarDirector.ts` | 状態の優先度(error > speaking > thinking > listening > idle)、吹き出し、表情、窓の開き直し | `avatarDirector.test.ts` |

### 外とのつながりを偽物にする

演出係(`avatarDirector.ts`)は、アバター窓へ合図を送るのに `cueChannel.ts`(Tauri のイベントか BroadcastChannel)を使う。
テストでは `vi.mock("./cueChannel", ...)` で偽物に差し替えて、「何を送ったか」を配列に記録するだけにした。
コアのテストで LLM を偽物にしている(`create_app(..., llm=モック)`)のと同じ考え方。

吹き出しのあと待機に戻る時間は `window.setTimeout` で数えているので、`vi.useFakeTimers()` で偽の時計にし、
`vi.advanceTimersByTime(8000)` で 8 秒進めて確かめる。

### 設定を分けた理由

`app/vitest.config.ts` をビルド用の `vite.config.ts` と分けた。ビルド用は 3 ページの入口と、手元の VRM を返す開発サーバーのプラグインを持つが、
テストには要らない。環境は `node`(DOM の偽物 jsdom は入れていない。計算だけなので要らない)。

## やってみる

```powershell
cd app; npm install
```
```powershell
npm test
```

書きながら回すときは `npm run test:watch`(ファイルを保存するたびに回り直す)。

## ハマりどころ

- **Vitest 3 は脆弱性の警告が出る。** 3.2 系は内部の部品(tinypool・@vitest/mocker)に既知の問題があり、`npm audit` が 0 でなくなる。
  4.1.12 にした(Vite 6 にも対応している)
- **npm 10 で `npm install vitest@4` が `Cannot read properties of null (reading 'edgesOut')` で止まった。**
  vitest の任意の依存(ブラウザ実行用の部品)が互いを指し合っていて、npm 10 の依存解決がつまずく。
  この PR のロックファイルは npm 11 で作った。**`npm install`・`npm ci` は npm 10 でもそのまま動く**(確かめた)。
  手元で vitest の版を上げ直すときに同じエラーが出たら、`npx npm@11 install` を使う
- **演出係のテストで、声の順番を間違えた。** 実際は「音声が届く(`audioArrived`)→ 鳴る → 鳴り終わる」。
  `audioArrived` を呼ばずに鳴らすと「声が出なかった」と判断して吹き出しを出す。テストが落ちて、実際の順番を読み直すきっかけになった

## 確認問題

1. `vite.config.ts` とは別に `vitest.config.ts` を置いたのはなぜか
2. 演出係のテストで `cueChannel` を偽物にしないと、何が困るか
3. three.js を使う `avatarStage.ts` を、なぜまだテストしていないのか。テストするには、どう分けるとよいか(健康診断の M3)
