# 31 色・角丸・書体を 1 か所に集める(デザイントークン)

## 一言で

色・角丸・書体を CSS 変数にして `app/src/theme/tokens.css` に集め、画面の CSS は変数だけを使う。
日本語の書体は npm の `@fontsource` で同梱し、文字と地の明るさの差(コントラスト比)は計算で確かめた。

## 背景

- 色の決まりが 2 系統あった。`styles.css` の計器盤の配色と、`avatar.css` の `--av-*` の別配色
- 記憶の窓には色の直書きが 10 か所。グラフの色は TS に直書き。色を変えたいのに、探して回る状態だった(健康診断 2026-11-30 の L6)
- 値はデザイン案(Claude の Design canvas「デスクトップ常駐3Dキャラクター 仮ビジュアル」)の紺 `#131C2E` と青緑 `#4CC9C6` から取った

用語:
- **デザイントークン**: 色・角丸・書体などの「見た目の決まり」に名前を付けて 1 か所に置いたもの。ここでは CSS 変数がその入れ物
- **CSS 変数(カスタムプロパティ)**: `--accent: #4cc9c6;` のように書き、`var(--accent)` で使う。`:root` に置くと全画面から読める

## しくみ

```
tokens.css(:root に変数)
   ├─ @import で @fontsource の 400.css / 600.css(書体)
   ↑ @import
styles.css(チャット・計器盤) ── var(--surface) など
settings.css(歯車)          ── var(--accent) など
```

1. 名前は「何色か」ではなく「何に使うか」: `--accent`、`--text-dim`、`--surface`。`--cyan` と付けると、色を変えたとき名前が嘘になる。用途の名前なら、値だけ直せば済む。明るい配色を足すときも、ここを切り替えるだけにできる
2. 層で並べてある: 地と面(`--bg-deep` → `--bg` → `--surface` → `--surface-2`)、文字、色の意味(accent・warn・danger)、白い面(`--paper`)、形(`--radius-s/m/l`、`--hit`)、書体
3. 書体は Google Fonts から読まず、`@fontsource/ibm-plex-sans-jp` を npm で入れて同梱した。理由は 2 つ
   - ネットが無くても同じ見た目になる
   - あとで CSP(外への通信を許す範囲の制限)で外を止められる(健康診断 L4)
4. 日本語の書体は巨大なので、fontsource は `unicode-range` で文字ごとに細かいファイルへ分けている。ブラウザは画面に出た文字を含むファイルだけ読む
5. **woff2** は圧縮された Web 用フォント形式。WebView2(Tauri の表示部分)は woff2 だけで足りる。だが fontsource の CSS は古い形式の woff も並べるので、dist が両方ぶん太る
6. グラフ(sigma)のように CSS 変数を読めない所の色は、`theme/palette.ts` に同じ値を置く方針(tokens.css 冒頭のコメント)。このコミットでは未作成で、後の PR の予定
7. 上の帯(CORE LINK など)は英語の等幅のまま残すと悠斗が決めた。ただしキャラ選択と「記憶」ボタンは日本語なので、`font` を上書きして画面の書体で出す

### 実測

- 400 と 600 の 2 太さで dist が約 7MB 増えた(woff2 3.3MB + woff 3.6MB)
- woff を外すには自分で `@font-face` を書く必要がある。手間に対して今は得が小さいので、そのままにした

### コントラスト比

文字と地の明るさの差を、WCAG の相対輝度の式で Python で計算した。基準は本文 4.5:1 以上。

- 本文 `--text`: 9.5〜15.7:1
- 補足 `--text-dim`: 4.6〜7.6:1
- 赤: 最初の `#d96459` は `--surface-2` の上で 4.2:1 しかなく届かなかった。`#e0736a`(4.8:1)に明るくした

## 一度に全部直さなかった

全画面を一気に直すと Windows での目視確認が大変なので、PR を画面ごとに分けた。

```
土台+チャット・歯車 → アバター窓 → 記憶の窓 → CSP → 右クリックメニュー
```

途中の記憶の窓のために、古い名前(`--panel`、`--dim`、`--cyan`、`--amber`、`--user`、`--mono`)を、新しい変数の**別名**として tokens.css の末尾に残した(`--panel: var(--surface);` の形)。記憶の窓の PR で消す。別名なら、古い CSS は書き換えなくても新しい色になる。

## 追記: アバター窓(PR 2 本目)

- アバター窓は以前、OS の明暗(`prefers-color-scheme`)で白と黒を切り替えていた。やめて、吹き出しは常に白い面(`--paper`)にした。透明窓の吹き出しは壁紙の上に出るので、OS の設定ではなく「どんな壁紙でも読めるか」で決めるべきだったため
- 白い面の上の文字には別の変数(`--paper-ink`・`--paper-dim`・`--paper-danger`)を用意した。紺の画面用の `--text-dim` を白い面に使うと、明るさの差が足りなくなる
- 壁紙の上に直接出す文字(居眠りの「z」、読み込みの案内)は `--on-desktop-*` と影の変数にした。地の色が決まらないので、影で読めるようにしている
- 吹き出しの書体 Zen Maru Gothic(500・700)をここで入れた。書体 4 つ(IBM Plex Sans JP 2 つ + Zen Maru 2 つ)で、dist の書体ファイルは合計約 17MB(woff2 と woff の両方)。配布のインストーラは圧縮されるので、実際に増える量はもっと小さい見込み(未確認)

## 追記: 記憶の窓(PR 3 本目)と、絵で描くところの色

- 記憶の窓の CSS を新しい変数へ移し、PR 1 で残した古い名前(`--panel` `--dim` `--cyan` など)の別名を消した。これで CSS の色はすべて `theme/tokens.css` から来る(健康診断 L6 の完了)
- **sigma(グラフ)は CSS を通らない**: WebGL と canvas で自分で描くので、`var(--text)` のような書き方は効かない。そこで `theme/palette.ts` の `readGraphColors()` が、グラフを作るときに 1 回だけ `getComputedStyle` で変数の値を読み、sigma に色の文字列として渡す。点ごと・描画ごとに読むと重いので 1 回だけにしている
- 色の正(source of truth)は tokens.css のまま。palette.ts には値を書かない(書くと 2 か所を直すことになる)
- 種類ごとの色分け(事実・出来事・人…)は「データの色」なので graphModel.ts に残した。ただし推測の点の色(`INFERRED_COLOR`)は `--warn` と同じ値にそろえ、コメントでつながりを書いた

## やってみる

```powershell
cd app
```
```powershell
npm install
```
```powershell
npm run build
```
```powershell
Get-ChildItem dist\assets\*.woff2 | Measure-Object Length -Sum
```
```powershell
Get-ChildItem dist\assets\*.woff2 | Measure-Object
```
```powershell
Get-ChildItem dist\assets\*.woff | Measure-Object Length -Sum
```

- 2 行目の Count が多い(日本語が細かく分かれている)ことと、Sum の合計を見る。`*.woff` は woff2 も拾わない(拡張子が完全一致)ので、別に数えられる

色が 1 か所で変わるのを見る:

1. `app/src/theme/tokens.css` の `--accent` を `#e8ae52` など別の色に書き換えて保存する
2. 下を実行して開き、送信ボタンや歯車のチェックの色が変わるのを見る
3. 見終わったら値を戻す

```powershell
npm run dev
```

## ハマりどころ

- **赤が 4.5:1 に届かない**: 地(`--bg`)の上では足りていても、一段明るい `--surface-2`(選んだ行・ボタン)の上では 4.2:1 だった。文字色は「一番明るい面の上」で測る
- **dist が 7MB 増えた**: 2 太さだけでも大きい。woff と woff2 の両方が入るため。WebView2 では woff は使われない(未確認: 実機で woff が読まれないことまでは見ていない)
- **日本語だけ別の書体になる**: 等幅(`--font-mono`)のままだと、日本語は等幅のフォントに無く別の書体へ落ちる。だからキャラ選択と「記憶」ボタンは `font` を上書きした
- **`--font-voice` の書体はまだ入れていない**: 変数だけ先に作った。Zen Maru Gothic(エヴァの吹き出し用)は、使う場所ができるアバター窓の PR で `@fontsource/zen-maru-gothic` を入れて読み込む。使わない書体を先に入れると配布物だけ増えるため
- **確認の範囲**: Linux の Playwright で画面写真を撮って見た目を確かめた。Windows 実機の確認はまだ

## 確認問題

1. 変数の名前を `--cyan` ではなく `--accent` にする利点は何か
2. 古い変数名(`--panel` など)を、書き換えずに別名として残したのはなぜか
3. 書体を Google Fonts から読まず、`@fontsource` で同梱した理由を 2 つ挙げよ
4. 日本語の書体が巨大でも、実際に読まれるのが一部で済むのは何のおかげか
5. 最初の赤 `#d96459` を `#e0736a` に変えたのはなぜか。どの面の上で、何:1 だったか
