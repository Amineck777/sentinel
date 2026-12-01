# 27 設定の置き場所の決まりと、既定値を1か所にする

## 一言で

「利用者が日常で変えるもの = 歯車の画面」「使いながら詰める調整用の値 = `config.yaml` と手入れ帳」と決めて、`MAINTENANCE.md` の冒頭に書いた。
あわせて、シェル(Tauri)の設定の既定値が Rust と TypeScript の2か所に手で書かれていたものを、**Rust を正にして、食い違ったらテストが落ちる**形にした。

## 背景

設計の健康診断(`docs/health/2026-11-30.md`)の M5。

- 「設定は歯車の画面で」という決まりがあった。ところがコアの設定 61 個のうち 52 個(記憶 40・感情 7 など)は歯車に無く、`config.yaml` で変える。決まりと実際がずれていて、新しい設定をどこに置くか迷う状態だった
- 決め方は3案から悠斗が選んだ。全部を歯車に出す案は、画面づくりが大きく、項目が多くて探しにくくなるので選ばなかった
- シェルの設定(アバターの表示・吹き出しの秒数など 11 項目)の既定値は、`app/src-tauri/src/settings.rs` の `Default` と、`features/settings/shellSettings.ts` の `DEFAULT_SHELL_SETTINGS` の両方に書いてあった。片方だけ直すと、起動直後(Rust から本当の設定が届くまで)とブラウザ開発で違う値になる

## しくみ

```
app/src-tauri/src/settings.rs     impl Default for ShellSettings   ← 正
        │ cargo test の frontend_defaults_match で比べる
        ▼
app/src/features/settings/shellDefaults.json                       ← 写し
        │ import
        ▼
shellSettings.ts   DEFAULT_SHELL_SETTINGS: ShellSettings = shellDefaults  ← 型の検査
```

### 「Rust が正」なのに JSON を置いた理由

計画では「TS は起動時に Rust から受け取る」だった。実際、Tauri の中では `get_settings` で受け取っている。
それでも TS に既定値が要るのは2つの場面があるから。

1. 起動直後、Rust の返事が来るまでの仮の値(アバター窓の最初の描画)
2. ブラウザ開発(`npm run dev`)。Tauri が無いので Rust に聞けない

そこで、TS 側は JSON の写しを読むだけにした。食い違いは、次の2段で止める。

- **Rust のテスト**(`settings.rs` の `tests::frontend_defaults_match`): `include_str!` で JSON をビルドに取り込み、
  ① 項目の名前の一覧が同じか、② JSON を `ShellSettings` に読んだ値が `Default` と同じか、を比べる
- **TypeScript の型**: `const DEFAULT_SHELL_SETTINGS: ShellSettings = shellDefaults` なので、JSON に項目が足りないと `tsc` が落ちる

CI の tauri ジョブに `cargo test` を足した(今までは clippy だけで、Rust のテストは CI で動いていなかった)。`make test` にも足した。

## やってみる

```powershell
cd app\src-tauri; cargo test
```

`frontend_defaults_match ... ok` が出る。`shellDefaults.json` の `avatarEmotionStrength` を 0.5 にして、もう一度動かすと落ちる(戻すのを忘れずに)。

## ハマりどころ

- **`serde(default)` は足りない項目を黙って埋める。** `ShellSettings` には `#[serde(default)]` が付いている(古い設定ファイルに新しい項目が無くても読めるように)。
  そのせいで、JSON から項目を1つ消しても、構造体に読むと既定値で埋まって「同じ」になってしまう。だから値を比べる前に、項目の名前の一覧を比べる
- **f32 は JSON の数にすると変わる。** 表情の強さ `0.45` は f32。`serde_json::to_value` で JSON の数(f64)にすると `0.44999998807907104` になり、JSON の `0.45` と一致しない。
  JSON を構造体(f32)に読んでから比べれば、両方 f32 の `0.45` になる
- **この環境では Tauri をビルドできない。** Claude の作業場所(Linux)には WebView の部品が無い。テストの部分だけを小さな別の crate に写して動かし、値を変えると落ちることを確かめた。本物は CI(Windows)で動く

## 確認問題

1. 設定を「歯車の画面」と「config.yaml と手入れ帳」に分けるとき、何で決めるか
2. Tauri の中では Rust から設定を受け取れるのに、TS に既定値が要るのはどんな場面か
3. 項目の名前を比べる前に値を比べると、何を見逃すか
4. f32 の値を JSON と比べるとき、どうすれば一致するか
