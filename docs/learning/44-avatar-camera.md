# 44 アバターの舞台 PR2(カメラの構図・ホイールで寄る・Ctrl+ドラッグで回す)

## 一言で
カメラを「**構図(全身・バストアップ・顔)× 見る向き(左右・上下・寄り)**」の 2 段にした(ADR 0122 の PR2)。構図は**骨の高さ**から距離を逆算するので、身長の違うモデルでも同じ見え方になる。
操作はホイール = 寄る、**Ctrl+左ドラッグ** = 回す。左ドラッグだけは窓の移動・撫でるのまま。吹き出しは頭のてっぺんの位置に追従させた。

## 背景
- 前のノート 43 の終わりに書いたとおり、それまでの構図は太ももあたりまでで固定。足元の丸影(PR1)は画面に映らず、初めて見えるのはこの PR から
- 開発用ページ(ブラウザ)にだけ `OrbitControls`(three.js 標準のマウス操作)が付いていて、デスクトップと操作が食い違っていた
- ぶつかる操作がいくつもある
  - 左ドラッグ = 窓の移動、撫でる(ADR 0114)
  - 中ボタンドラッグで回す案は、タッチパッドで押しにくいので外した。**Ctrl+左ドラッグはユーザーが設計で決めた**
- 用語
  - **yaw / pitch**: 左右に回す角度 / 上下に回す角度
  - **project**: 3D の点をカメラ越しに画面の座標へ写すこと(three.js の `Vector3.project`)
  - **passive リスナー**: 「preventDefault しません」と約束して付けるイベント処理。ブラウザはスクロールを待たずに進められる

## しくみ
```
右クリックメニュー / 歯車(構図)   ホイール / Ctrl+左ドラッグ(見る向き)
        └──────────┬────────────────┘
                   ▼
   useCameraControl.ts ── 即座に ──▶ stage.setCamera(preset, view)
        │                              │ applyCamera
        │ 0.4 秒まとめて保存           ▼
        ▼                        framePreset(骨の高さ, 視野角) → targetY, distance
   設定 avatarCameraPreset /           orbitPosition(targetY, distance, view) → カメラ位置
   avatarCameraView (settings.rs)
                                 毎フレーム reportHeadTop ─▶ --avatar-head-top(CSS 変数)
```

### 1. 構図は骨の高さから逆算する(`scene/camera.ts` の `framePreset`)
- `FRAMES` が構図ごとに「映したい範囲の下端・上端」を骨の高さの式で持つ。例: 全身は足元 -0.06m〜頭 +0.14m
- 画面の上に**吹き出し用の余白(room)**を空ける。映したい範囲が画面の `1 - room - 下の余白` に収まるように、画面全体の高さを出す
- 視野角(fov)から距離を出す: 画面の半分の高さ ÷ tan(fov/2)。見る点の高さ(targetY)も同時に決まる
- 骨は `avatarStage.ts` の `measureBody` が **T ポーズ(読み込み直後)**で測る。胸の骨が無いモデルは背骨、首が無ければ頭の少し下で代用
- 前の `frameModel` は「頭の高さ × 0.38」という 1 本の式だった。今は構図ごとに範囲を書けるので、「顔だけ」のような別の構図が足せる

### 2. 見る向きは見る点の周りの球面座標(`orbitPosition`)
- 見る点は `(0, targetY, 0)` に固定。カメラはその周りを yaw・pitch で回り、距離は `distance × zoom`
- 範囲は `VIEW_LIMITS`: 左右 ±70・上下 -10〜30・寄り 0.6〜1.6。**後ろ姿や真下は見せない**(髪の裏や足の裏は作り込まれていない)
- `clampView` は NaN や数でない値も正面に戻す。手で書き換えた設定対策(ノート 43 の `sanitizeCustom` と同じ発想)
- ホイールの寄りは**掛け算**(`exp(deltaY * 0.0012)`)。足し算だと、寄った所と引いた所で手応えが変わる

### 3. 操作(`useCameraControl.ts`)
- ホイール: `canvas` に `addEventListener("wheel", ..., { passive: false })` で直接付ける。理由は「ハマりどころ」
- Ctrl+左ドラッグ: `startRotate` が mousedown で呼ばれ、Ctrl が押されていれば `window` に mousemove / mouseup を付けて true を返す。呼び出し側(`AvatarApp.tsx`)は true なら撫でる・窓移動の判定をしない
- ドラッグ中は設定を待たず `view` の ref を書き換えて即座に `setCamera`。保存は離したとき 1 回だけ
- 回している間は**クリック透過を止める**: `AvatarApp.tsx` の `holding` に `isRotating` を足した。透過に切り替わると窓へマウスイベントが届かなくなり、ドラッグが途中で切れるため(撫でている間と同じ理屈)
- 右クリックメニュー(`ContextMenu.tsx`)に構図の小さなボタン 3 つと「正面に戻す」。`camera-` で始まる項目はこの窓の中で処理し、Rust へは送らない。構図を選ぶと見る向きは正面に戻る

### 4. 保存と「跳ね戻り」対策
- 見る向きは設定 `avatarCameraView` に保存し、次の起動でも同じ見え方にする。Rust 側は `settings.rs` の `CameraView`(`#[serde(default)]` なので古い設定でも読める)、既定は `shellDefaults.json` にも写してある
- ホイールは細かく何度も来るので **0.4 秒の debounce**(最後の入力から 0.4 秒たってからまとめて書く)。設定ファイルを書きすぎない
- 保存すると `settings://changed` の知らせが返ってきて、フックがそれをカメラへ当てる。ところが**回している最中に古い値の知らせが届くと、カメラが一瞬戻る**。そこで自分で動かした直後 1.5 秒(`ECHO_GUARD_MS`)は知らせを当てない
- 保存時は `shellRef`(最新の設定)に patch をかぶせる。古い設定をまるごと書いて、ほかの項目を巻き戻さないため

### 5. 吹き出しを頭に追従させる(`reportHeadTop`)
- 以前は吹き出しは窓の上の固定位置。カメラが動くと頭とずれる
- 毎フレーム、頭の骨 +0.14m を `project` して、画面上の高さ(CSS ピクセル)を出す
- 変わったときだけ `onHeadTop` で知らせ、`AvatarApp.tsx` が `--avatar-head-top` に **style を直接書く**。React の state にすると毎フレーム再描画になる
- **2px 未満の変化は無視**。呼吸やうなずきで頭が微かに動くたびに吹き出しがぷるぷるしないように
- 頭の上に 110px(`BUBBLE_MIN_ROOM`)無いときは `bubble-pinned` クラスを付け、従来どおり窓の上に固定(顔の構図で寄った場合など。顔に重なるのは許容)
- `applyCamera` と窓の高さが変わったときは `lastHeadTop` を NaN に戻して、次のフレームで知らせ直す
- CSS は `avatar.css` 末尾。`:not(.bubble-pinned)` のときだけ `bottom: calc(100% - var(--avatar-head-top) + 14px)` で配置

### 6. 計算と three.js を分ける(43 と同じ)
- `camera.ts` は three.js を import しない。`camera.test.ts`(Vitest)で範囲・構図・位置の式を試せる
- three.js のカメラに当てるのは `avatarStage.ts` の `applyCamera` だけ

## やってみる
リポジトリ直下で 1 行ずつ(PowerShell)。

```
cd app
npx vitest run src/features/avatar/scene/camera.test.ts
npm run lint
cd src-tauri
cargo test frontend_defaults_match
```

- アプリで: アバターの上でホイール(寄る・引く)、Ctrl を押しながら左ドラッグ(回る)。右クリック → 「正面に戻す」。回してからアプリを再起動して、同じ見え方か見る
- 全身にして足元の丸影が見えるか、夕・夜の照明で確かめる
- 値を変えたいときは `camera.ts` の `FRAMES` と `VIEW_LIMITS`(MAINTENANCE.md「カメラ」に「こうなったらどこを直す」の表がある)

## ハマりどころ
- **ホイールで `preventDefault` が効かない。** React の `onWheel` は passive で付くため、`preventDefault` が無視される(窓がスクロールしようとする)。`useEffect` で `addEventListener("wheel", ..., { passive: false })` を直接付ける。行単位のホイール(`deltaMode` 1)はピクセルに直す(×40)
- **回している最中にマウスを見失う。** クリック透過に切り替わると、窓へマウスイベントが届かない。`holding` に `isRotating` を足して、回している間は透過にしない
- **設定の知らせでカメラが跳ね戻る。** 保存の知らせが古い値で返ってくる。自分で動かした直後 1.5 秒は当てない。1.5 秒という値は経験的で、根拠のある計算ではない
- **ref に render 中に代入すると ESLint に叱られる。** `react-hooks/refs` のルール。最新の設定を持つ `shellRef` は、`useEffect` の中で代入する
- **大きなリボンが切れた。** headless Chromium で AliciaSolid(サンプルの VRM)を撮って確かめて気づいた。胸から上・顔の上端を頭 +0.2m に広げた(全身は +0.14m のまま)。髪飾りが大きいモデルは `top` を上げる
- **全身が既定になって見た目が変わる。** 前の固定構図は太もも辺りまでで、全身になると体が小さく映る。PR1 の丸影はここで初めて見える
- **開発用ページの操作が変わる。** `OrbitControls` をやめたので、ブラウザでも左ドラッグでは回らない。Ctrl+左ドラッグ。試すときの食い違いをなくすための選択
- **未確認:** 実機(Windows)での手応え(`DEG_PER_PX`・ホイール係数)。タッチパッドの 2 本指スクロールでの寄り方。AliciaSolid 以外のモデルでの 3 構図の見え方

## 確認問題
1. 構図を骨の高さから決める利点は何か。`room` は何のためか。
2. 見る向きの範囲を制限するのはなぜか。`clampView` は数でない値をどうするか。
3. 回すのを Ctrl+左ドラッグにした理由は。回している間にクリック透過をどうするか、なぜか。
4. React の `onWheel` ではなく `addEventListener` を使うのはなぜか。
5. ホイールの保存を 0.4 秒まとめるのはなぜか。さらに 1.5 秒の「知らせを当てない」時間はなぜ要るか。
6. 吹き出しの位置を state ではなく CSS 変数に直接書くのはなぜか。2px 未満を無視する理由は。
7. 頭の上に余白が無いとき、吹き出しはどうなるか。
