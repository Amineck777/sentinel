# 32 CSP を Tauri アプリに設定する

## 一言で
`csp: null`(何でも許す)をやめ、「アプリ自身と手元のコア以外とは話さない」という決まりを `app/src-tauri/tauri.conf.json` の `app.security` に書いた。項目ごとに、実際に使っているものだけを許している。

## 背景
- 以前は `csp: null`。健康診断 2026-11-30 の L4。「配布の前、または Web 検索で外の文や画像を画面に出す前に必ず入れる」と決めていた
- 今の害は小さい。返事は `innerHTML` を使わず React で出しているので、HTML が混ざっても文字として表示されるだけ
- ただし外の文を出し始めると、HTML や script が混ざる可能性が出る。CSP はそのときの**最後の守り**
- 書体を同梱した(PR #53/#54、ノート 31)ので、外のネットへ出る必要が 1 つも無くなった。入れどきだった

用語:
- **CSP(Content Security Policy)**: 画面(WebView)が読み込んでよいもの・つないでよい先を、種類ごとに列挙した決まり。破ると WebView が止めて Console に出す
- **オリジン**: 「http://127.0.0.1:8765」のように、方式 + ホスト + ポートの組。`'self'` は「このアプリ自身のオリジン」
- **nonce / ハッシュ**: インラインの script・style に付ける使い捨ての印。CSP 側に同じ印があるものだけ許す
- **blob: URL**: ブラウザのメモリ上のデータを指す `blob:...` の URL。VRM や声を一度メモリに読んで使うときに出る
- **data: URL**: データそのものを URL に埋めた形

## しくみ
考え方は 1 つ。`default-src 'self'` で「全部自分だけ」から始め、必要な種類だけ穴をあける。

| 項目 | 許したもの | 理由 |
|---|---|---|
| script-src | `'self'` のみ | 本題。外のスクリプトと `eval` を止める |
| connect-src | `ipc:` `http://ipc.localhost` | Tauri の呼び出し(invoke)の通り道 |
| | `http://127.0.0.1:*` `ws://127.0.0.1:*` | コアの API と WebSocket。起動ごとに番号が変わる(managed モード)ので `*` |
| | `blob:` `data:` | VRM を blob で読む |
| img-src | `data: blob:` | VRM の中の絵(テクスチャ) |
| media-src | `blob:` | 声(合成した音) |
| worker-src | `blob:` | 記憶のグラフの配置計算。下で説明 |
| font-src | `data:` | Vite は小さいファイルを `data:` で埋め込むことがある |
| style-src | `'unsafe-inline'` | React の `style` 属性が 12 か所ほどある |
| object-src / frame-src | `'none'` | 使わない |
| base-uri | `'self'` | `<base>` で相対 URL の基準を書き換えられないように |

### worker-src が blob: の理由
- グラフの配置計算(`graphology-layout-forceatlas2`)は、関数を**文字列にして Blob を作り、そこから Worker を起こす**(`helpers.js` の `createWorker`)
- つまり Worker の出どころが `blob:`。許さないと、記憶の窓のグラフが動かない(配置されない)

### 配布用 csp と開発用 devCsp
- `csp`(配布)と `devCsp`(`tauri dev` のとき)の 2 つを書いた
- 開発中は Vite が出す画面を使う。そのため devCsp だけに足したもの:
  - `ws://localhost:5173` と `http://localhost:5173`(HMR = 書き換えがすぐ画面に反映される仕組み)
  - `script-src 'unsafe-inline'`(React Refresh のインラインの準備スクリプトのため)
- 配布の csp には入れない。`script-src` を `'self'` のままにするのが本題だから

## やってみる
Windows PowerShell で 1 行ずつ。

```
cd app
npm run tauri dev
```

1. 開いた各窓(チャット・アバター・記憶・設定)で、右クリック →「検証」で開発者ツールを開く
2. Console を見て、`Content Security Policy` や `Refused to` の赤い行が無いことを確かめる。アバターで声を出し、記憶の窓でグラフを動かしてから見る
3. わざと壊す: `app/src-tauri/tauri.conf.json` の `devCsp` の `connect-src` から `http://127.0.0.1:*` と `ws://127.0.0.1:*` を消して保存し、`npm run tauri dev` をやり直す
4. コアにつながらなくなり、Console に `Refused to connect` が出るのを見る
5. 消した 2 つを戻して、もう一度起動し、つながることを確かめる

(確認項目は `.claude/skills/windows-verify/SKILL.md` の 6 番にも入れた)

## ハマりどころ
実機での確認はまだ。調べて先回りした点を残す。

- **style-src に nonce が入ると 'unsafe-inline' が無視される**
  - Tauri は配布の HTML の script と style に、nonce やハッシュを自動で足す
  - CSP の決まりで、`style-src` に nonce があると、ブラウザは `'unsafe-inline'` を**無視する**。React の `style` 属性が全部止まる
  - 対処: `dangerousDisableAssetCspModification: ["style-src"]`。style-src だけ Tauri に触らせない(script-src は触らせる = nonce が付いて安全側)
  - 名前に dangerous と付くのは、Tauri の自動の守りを一部切るため。範囲を style-src に絞ったのが肝
- **connect-src の番号は `*`**: managed モードではコアのポートが毎回変わる(ノート 01・02)。固定にすると配布版で必ずつながらない
- **壊れると絵が出ない**: three.js(アバター)や sigma(グラフ)は blob や data を多用する。見た目の PR が済んでから、単独の PR にした(崩れたとき原因が CSP だと分かるように)
- **Linux では確かめきれない**: `cargo build` で設定が読めるところまで。動きは Windows の実機(未確認)

## 将来の宿題
Web 検索で外の画像を出すなら、2 択を決める。
- `img-src` に出どころを足す(単純だが、外へ通信が出る)
- コアが取ってきて `data:` で渡す(画面は外へ出ないまま。こちらが方針に合う)

## 確認問題
1. `csp: null` のとき、今の害が小さいのはなぜか。それでも入れたのはなぜか
2. `connect-src` の `127.0.0.1` のポートを `*` にした理由は
3. グラフの窓で `worker-src blob:` が要る理由は
4. `dangerousDisableAssetCspModification` で style-src だけ除いたのはなぜか
5. devCsp にだけあって csp に無い項目は何と何か。なぜ配布に入れないか
