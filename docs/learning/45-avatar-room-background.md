# 45 アバターの舞台 PR3(部屋モードと背景)

## 一言で
アバター窓に「透明モード(今まで)/ 部屋モード(背景つきの小窓)」の切り替えを足した(ADR 0122 の PR3)。部屋モードは**クリック透過しない**・**窓の大きさをモードごとに覚える**・**背景の画像は Rust が設定済みのファイルだけ読む**のが要点。
ついでに「TypeScript は重い? Rust にすれば速い?」に答えるため、1 フレームの計算時間を試験パネルに出した。

## 背景
- 前のノート 43(照明・FPS)・44(カメラ)の続き。体だけが立つ透明窓に、背景を付けたくなった
- 透明と部屋の切り替えは**ユーザーが決めた**。部屋の中身は PR3 では単色・グラデーション・画像。HDRI(全周の背景画像)と glTF の部屋は PR4
- 用語
  - **VRAM**: GPU のメモリ。大きなテクスチャを置くと食う
  - **ImageBitmap**: ブラウザがデコードした画像。canvas に描き写せる
  - **cover**: CSS の `background-size: cover`。縦横比を保ったまま窓を覆い、はみ出しを切る
  - **EMA(指数移動平均)**: 古い値の効きを少しずつ減らす平均。ガタつく計測値をなだらかにする

## しくみ
```
設定 avatarBackgroundMode / RoomKind / RoomColors / RoomFile
   │ settings.rs の replace で「古いモード」と比べる
   ├─ 変わった ─▶ layout.rs switch_avatar_mode(窓の大きさ入れ替え・右下固定)
   └─ 通知 settings://changed ─▶ useRoomBackground.ts
                                    ├ 単色/グラデ ─▶ stage.setBackground
                                    └ 画像 ─▶ invoke(read_avatar_room_file) ─▶ decodeRoomImage
                                              (2048px に縮め canvas へ) ─▶ stageBackground.ts
```

### 1. 部屋モードはクリック透過しない(`AvatarApp.tsx`)
- 透明モードは、体に光線(ray)が当たらない所を下のアプリへ通す。部屋モードで同じことをすると、**見えている背景をクリックしたのに下のアプリに届く**=「見えているのに触れない窓」になり混乱する
- そこで部屋モードでは常に捕まえる。背景をつかむと窓が動く(`hoverPart` が null = 体に光線が当たらない、を「背景」と見なす)。体の上なら今までどおり撫でる・触れる
- 窓が透明ではなくなるので、角は canvas の CSS `border-radius` で丸める。窓自体は透明なので角の外は透ける
- 右下につまみを置き、`startResizeDragging("SouthEast")` で大きさを変える。呼ぶには `capabilities/avatar.json` に `core:window:allow-start-resize-dragging` が要る(アバター窓は権限を最小にしてあるので、足し忘れると動かない)

### 2. 窓の大きさをモードごとに覚える(`layout.rs`)
- 透明は 360×560、部屋は初め 480×560(`ROOM_DEFAULT_SIZE`)。切り替えのたびに窓が同じ大きさだと、部屋で広げた大きさが失われる
- `WindowLayout` に持つのは **「いまでないモードの大きさ」を 1 つだけ**(`avatar_other_size`)。切り替え時に「今の大きさ」と入れ替える。モードごとに 2 つ持つより単純(どちらが今かを別に管理しなくてよい)
- 入れ替えは `Option::replace`: 今の大きさを入れて、前に入っていた値(なければ既定)を取り出す
- **右下の角を動かさない**(`keep_bottom_right`)。アバターは画面の右下に立たせることが多く、左上固定で広げると画面外にはみ出す。新しい左上 = 今の左上 + 旧サイズ − 新サイズ
- 動かすのは `move_window` の「予約」付き。ふつうに動かすと、チャット窓が付いてきてしまう(layout.rs の「一緒に動かす」の仕組み)

### 3. 設定の `replace` でモードの変化を見る(`settings.rs`)
- 設定は丸ごと置き換える作りなので、「前の値」は置き換えた瞬間にしか手に入らない。`std::mem::replace` で古い設定を取り出し、そのモードを覚えておく
- 古い値 ≠ 新しい値のときだけ `switch_avatar_mode`。設定の保存のたびに窓が入れ替わると困る
- 入れ替えは通知(`emit`)の前に済ませる

### 4. 画像は Rust が「設定済みのファイル」だけ読む(`room.rs`)
- `read_avatar_room_file` は**引数でパスを受けない**。設定の `avatar_room_file` だけを読む。画面側が乗っ取られても任意のファイルは読めない(モデルの `read_avatar_model` と同じ考え方)
- 拡張子は png・jpg・jpeg・webp、大きさは 64MB まで。フロントの `IMAGE_EXTENSIONS`(`background.ts`)と同じ一覧にしてある。ずれると片方で弾かれる
- `update_settings` でも、設定されたパスが実在するファイルか確かめる
- 返すのはバイト列のまま(`ipc::Response`)。JSON にすると巨大になる

### 5. 画像をテクスチャにする(`background.ts`・`stageBackground.ts`)
- **縮める**: `fitImageSize` で長い辺を 2048px 以下に。4K 写真をそのまま GPU に置くと VRAM を食うため
- **canvas に描き写してから `CanvasTexture`**: ImageBitmap を直接テクスチャにすると**上下が逆**になる(ImageBitmap には `flipY` が効かない)。canvas に描けば向きが正しい
- **窓いっぱいに切り取る**: `coverUv` が画像と窓の縦横比から `texture.repeat` と `offset` を出す。three.js の背景の平面は texture の `uvTransform` を使うので、これで cover になる。窓の縦横比が変わる(リサイズ)たびに合わせ直す
- **夜は背景も暗く**: 主光源+環境光の量から明るさ(下限 0.45)を出す。画像・グラデはテクスチャ側の `scene.backgroundIntensity`、**単色は色に明るさを掛ける**(単色の背景には `backgroundIntensity` が効かない)
- **背景を替えたら前のテクスチャを `dispose`**。three.js のテクスチャは JS が捨てても VRAM に残る
- 計算(`background.ts`、three.js を知らない)と three.js への反映(`stageBackground.ts`)を分け、前者を Vitest で試す(43・44 と同じ)

### 6. 読めなかったときは描き続ける(`useRoomBackground.ts`)
- 画像が読めない(消えた・大きすぎる・壊れている)ときはグラデーションで描き続け、理由を試験パネルに出す
- React の lint(`react-hooks/set-state-in-effect`)に合わせ、effect の中で「エラーの文を出す/消す」を state に書き分けない。**state には「どのファイルで失敗したか」だけ**を持ち、今のファイルと同じなら表示する、という判定は描画時に行う。ファイルを選び直せば自動で消える

### 7. 計測を足した(`avatarStage.ts` の `FrameTimer`)
- 試験パネルに「1 フレームの計算(TS)」と「描く命令(GPU へ渡すまで)」を EMA で表示
- 発端: ユーザーの「TS は重くない? Rust にすれば速い?」。headless Chromium(ソフトウェア描画)での目安は**計算 0.6ms・描く命令 1.4ms**。45FPS の持ち時間は約 22ms なので、TS はほとんど効いていない。重さは**GPU 側(三角形・画素の数)**
- 限界: これは「命令を出すまで」の時間。命令を出した後に GPU が実際に描く時間は別に動くので、この方法では測れない(**GPU の時間は未計測**)

### 8. CI と素材
- `.github/workflows/ci.yml` の禁止拡張子に `hdr`・`exr`・`glb` を足した。PR4 で使う素材は再配布できないものが多く、誤って git に入れないため
- `.png`・`.jpg` は UI のアイコンなどで使うので止めない。背景画像は git の外(例 `persona_private\backgrounds\`)に置く

## やってみる
リポジトリ直下で 1 行ずつ(PowerShell)。

```
cd app
npx vitest run src/features/avatar/scene/background.test.ts
npm run lint
cd src-tauri
cargo test room
cargo test mode_switch_keeps_bottom_right_corner
```

- アプリで: 右クリック →「背景: 部屋」。窓が左へ広がり、右下の角が動かないこと。背景をドラッグして窓が動くこと、体の上では撫でられること
- 右下のつまみで大きさを変え、「透明」に戻して「部屋」に戻す。広げた大きさが戻るか
- 歯車「背景」で画像を選ぶ。不正な拡張子(.txt など)や存在しないファイルでエラー文が出て、グラデーションで描き続けるか
- 夜の照明にして、背景が暗くなるか(下限 0.45)

## ハマりどころ
- **画像が上下逆に出る。** ImageBitmap をそのまま `Texture` にすると `flipY` が効かない。canvas に描き写して `CanvasTexture` にする
- **単色の夜に暗くならない。** `scene.backgroundIntensity` は単色の背景に効かない。色そのものに明るさを掛ける
- **「見えているのに触れない」窓。** 部屋モードで透明モードと同じクリック透過をすると、背景のクリックが下のアプリへ抜ける。部屋モードでは透過を止める
- **(先回りした対策)広げたら画面の外にはみ出す。** 左上固定で広げると起きうるので、最初から右下固定の `keep_bottom_right` にした
- **(先回りした対策)切り替えでチャット窓が付いてくる。** 予約なしで窓を動かすと起きうるので、`move_window` の予約付きを使った
- **(先回りした対策)リサイズのつまみが動かない。** capability に `core:window:allow-start-resize-dragging` が無いと拒否されるので、最初から足した
- **lint(`react-hooks/set-state-in-effect`)。** effect の中でエラー文を state に書き込む形を叱られた。「失敗したファイル」を持ち、表示判定を描画時にする形にした
- **TS が重いと思い込んでいた。** 測ったら 0.6ms。Rust に書き直す前に、まず測る(ノート 41 と同じ)
- **未確認:** 実機(Windows)での計測値と GPU の実描画時間。右下リサイズの手応え。非 ASCII を含むパスの画像の読み込み。複数ディスプレイで右下固定がはみ出さないか

## 確認問題
1. 部屋モードでクリック透過をやめるのはなぜか。背景をつかんだら窓が動くのはどう判断するか。
2. 窓の大きさを「いまでないモード」の 1 つだけ持つ利点は何か。入れ替えに使う `Option::replace` は何を返すか。
3. 窓を広げるとき右下の角を保つのはなぜか。新しい左上はどう計算するか。
4. `replace` で `std::mem::replace` を使うのはなぜか。モードが変わらないときに窓を入れ替えないのはなぜか。
5. 背景の画像を、パスを引数で渡さず Rust が設定済みのファイルだけ読む理由は。
6. ImageBitmap をテクスチャにせず canvas を経由するのはなぜか。単色の夜の暗さはどう実現するか。
7. 「描く命令」が 1.4ms と分かっても、GPU の描画時間は分からないのはなぜか。
