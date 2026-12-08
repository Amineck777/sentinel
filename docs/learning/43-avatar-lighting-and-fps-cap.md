# 43 アバターの舞台 PR1(照明のプリセット・足元の丸影・FPS の上限)

## 一言で
アバター窓の光を **主光源 + 半球の環境光 + 足元の丸影の 3 つだけ**にし、朝昼夕夜のプリセットを時計に合わせて混ぜるようにした(ADR 0122 の PR1)。
あわせて、GPU を LLM と分け合うので **FPS の上限(既定 45)と描画解像度の上限(1.5 倍)**を入れた。値の計算は three.js を知らない部品に分け、Vitest で試せる。

## 背景
- アバター窓は「透明な窓に体だけ描く」作りで、光は平行光 1 つ + 環境光、カメラも固定だった。時間帯で見た目を変えたい、が出発点
- 制約は GPU(VRAM 8GB)を LLM(Ollama)と共有していること。アバター窓が重いと返事が遅くなる
- ADR 0122 は全体を 4 つの PR に分けている(PR1 照明と FPS 上限 / PR2 カメラ / PR3 部屋モードと単色・画像 / PR4 HDRI と glTF 部屋)。このノートは PR1 だけ
- 用語
  - **MToon**: VRM が使うトゥーン調(アニメ塗り)のシェーダ
  - **シャドウマップ**: 光の側から深度を描いておき、影かどうかを判定する本物の影の方式
  - **色温度(K)**: 光の色味。小さいほど橙、大きいほど青白い

## しくみ
```
歯車「照明と描画」(StageSection.tsx)
   │ avatarLightPreset / avatarLightCustom / avatarGroundShadow / avatarFpsCap
   ▼
avatarStage.ts ── resolveLight(preset, custom, now) ──▶ LightParams   (scene/lighting.ts: 計算だけ)
   │                                                       │
   │  毎フレーム: effectiveFps(状態FPS, 上限)              ▼
   │  (scene/renderBudget.ts: 計算だけ)         StageLights.apply(...)  (scene/stageLights.ts: three.js)
   ▼                                              主光源 / 半球光 / 足元の丸い板
 描く or 飛ばす
```

### 1. 光は 3 つだけ
- 主光源(`DirectionalLight`)、環境光(`HemisphereLight`)、足元の丸影。ここで絞った理由
  - 光が多いほど重い
  - MToon は光が多いと、顔の影が汚れやすい
  - 環境光に `AmbientLight` ではなく `HemisphereLight` を選んだのは、空の色が上から・床の色が下から当たって、**上下で色が違う**ぶん立体感が出るから。前は Ambient だった
- 選べる照明は「時計に合わせる(既定)・朝・昼・夕・夜・自分で調整」の 6 つ(`lighting.ts` の `LightPreset`)

### 2. 影はシャドウマップを使わず、丸い板
- 本物の影は体と服をもう一度描くので重い。VRAM を LLM と分けるので見送った(PC 買い替え時に再検討、`FUTURE_IDEAS.md`)
- 代わりに `stageLights.ts` が、ぼかした丸(64px の canvas に放射グラデーション)を貼った板を地面に寝かせて置く
- 板の細工: 深度は書かない(`depthWrite: false`)、床とぴったり重なるとちらつくので 0.002 浮かせる、`renderOrder = -1` で先に描く
- 毎フレーム、腰の骨の真下へ動かし、大きさは頭の高さから決める(`placeShadow`)。重心移動で腰が動いても影がついてくる

### 3. 計算と three.js を分ける
- `lighting.ts` と `renderBudget.ts` は three.js を import しない。入力は数、出力も数 → `lighting.test.ts`(Vitest)で試せる
- three.js に当てるのは `stageLights.ts` だけ。既存の `blink.ts` / `pose.ts` と同じ分け方
- 試験で押さえていること: 時間帯の切り替え時刻、境目ちょうどが半々になること、**1 分ごとの変化が小さいこと**(ぱっと変わらない)、方位・高さのベクトル、「影の濃さ < 当たりのしきい値」

### 4. 時計連動は 2 つのプリセットを線形に混ぜる
- 朝 6:00 / 昼 10:00 / 夕 16:00 / 夜 19:00。境目の前後 30 分(`BLEND_MINUTES`)で、前のプリセットから次へ `mixLight` で混ぜる。例: 9:30 は朝 100%、10:00 は半々、10:30 で昼 100%
- 数値は普通に線形補間。**色は 0xRRGGBB の数のまま混ぜず、赤・緑・青の成分ごとに混ぜる**(`mixColor`)。数のまま混ぜると、桁をまたいで関係ない色になる
- 計算し直すのは 30 秒に 1 回(`avatarStage.ts` の `updateLighting`)。時計連動は分単位でしか変わらないので、毎フレームやる意味がない。auto 以外のときは歯車で変えた瞬間(force)だけ
- どの設定でも `LIGHT_FLOOR` より暗くしない(夜・自分で調整で顔が見えなくなるのを防ぐ)

### 5. 色温度を RGB にして、sRGB として three.js に渡す
- `kelvinToRgb` は Tanner Helland の近似式(対数とべき乗の式)。6500K 前後でほぼ白
- 出てくるのは**見た目の色(sRGB)**。three.js は内部でリニア(物理的に足し算できる値)で計算するので、`setRGB(r, g, b, THREE.SRGBColorSpace)` と空間を明示して入れる。指定しないと色が不自然に明るく・薄くなる
- 空・床の色も同じく `setHex(..., SRGBColorSpace)`

### 6. FPS と解像度の歯止め(`renderBudget.ts`)
- 描く FPS = 状態ごとの FPS と歯車の上限(24/30/45/60、既定 45)の **min**(`effectiveFps`)。居眠り 10・うとうと 15 など下げる仕組みはそのまま生きる
- 描画解像度の倍率は `MAX_PIXEL_RATIO = 1.5` まで。4K の拡大率 2〜3 のまま描くと、画素が 4〜9 倍になるため。1.5 なら 1 画素の線がにじまない程度には細かい
- 試験パネル(アバターをダブルクリック)の「描画」で、いまの FPS・三角形・テクスチャ数が見える(`FpsMeter`、`renderer.info`)

### 7. 影を描くとクリック透過が壊れる
- クリック透過は「カーソル下の画素の不透明度」で、体の上か透明な所かを決めている(ADR 0114)
- 影を描くと、**影の上でもクリックを吸ってしまう**。そこで当たりのしきい値 `HIT_ALPHA` を 24 → 120 に上げ、影の最大の濃さ `SHADOW_MAX_OPACITY` を 0.32(≒ 82/255)にした
- 「影 < しきい値」は試験で保証(後で誰かが影を濃くしたらテストが落ちる)
- 代償: 体の縁の半透明な 1 画素ほどは当たりから外れる(ADR の「悪くなること」)

### 8. 設定の既定値は Rust が正
- 保存する設定の既定は `app/src-tauri/src/settings.rs` が正。`shellDefaults.json` はその写しで、`cargo test` の `frontend_defaults_match` が照合する
- 入れ子の `LightCustom` も `#[serde(default, rename_all = "camelCase")]` で、JSON の形(`keyIntensity` …)をフロントの型に合わせる。`default` があるので、項目が欠けた古い設定でも読める
- 知らない値は読み替える: 照明の名前は `toLightPreset` で auto に、FPS 上限は `toFpsCap` で近い選択肢に、自分で調整の値は `sanitizeCustom` で範囲に収める(手で書き換えた設定対策)

## やってみる
リポジトリ直下で 1 行ずつ(PowerShell)。

```
cd app
npx vitest run src/features/avatar/scene/lighting.test.ts
cd src-tauri
cargo test frontend_defaults_match
```

- アプリで: 歯車 → アバター →「照明と描画」で、朝・昼・夕・夜を切り替えて顔の色を見る。FPS の上限を 24 にして、試験パネルの「描画」の FPS が下がるのを見る
- 値を変えたいときは `lighting.ts` の `TIME_PRESETS`(MAINTENANCE.md「アバターの舞台」に「こうなったらどこを直す」の表がある)

## ハマりどころ
- **2700K だと MToon が橙に染まりすぎた。** headless Chromium でスクリーンショットを撮って見た結果で、実機ではない。MToon は光の色がよく乗る。夕を 3800K、夜を 4200K に上げた(自分で調整の下限は 2700K のまま)
- **影を足したらクリックが影の上でも反応する。** 上の 7。しきい値を上げ、影の濃さと一緒に動かす必要がある。片方だけ直すと壊れるので試験で縛っている
- **色が思った色にならない。** sRGB の値をそのまま `setRGB` に入れると、three.js はリニアだと思って扱う。`SRGBColorSpace` の指定が要る
- **足元の影は、いまの画面では見えない。** 構図が太もものあたりまでで足元が映らないため。PR2 のカメラ(全身・バストアップ・顔、ホイールで寄る、Ctrl+左ドラッグで回す)の「全身」で見えるようになる。左ドラッグは窓の移動・撫でるに使っているので、回転は Ctrl 付きにした
- **未確認:** 実機(Windows・RTX 4060 Ti)での見た目と FPS。LLM と同時に動かしたときの返事の遅さへの影響(MAINTENANCE の「見直す条件」に `bench_chat.py` で測ると書いてある)。本番のアバターでのプリセットの明るさ

## 確認問題
1. 光を 3 つに絞ったのはなぜか。環境光に Hemisphere を選んだ理由は。
2. 本物の影(シャドウマップ)を使わず丸い板にしたのはなぜか。
3. `lighting.ts` と `stageLights.ts` を分けると、何が嬉しいか。
4. 時計連動で色を混ぜるとき、なぜ RGB 成分ごとにするのか。計算し直すのが 30 秒に 1 回でよいのはなぜか。
5. `kelvinToRgb` の結果を three.js に入れるとき、何を指定するか。なぜ要るか。
6. 影を描くと何が困り、`HIT_ALPHA` と `SHADOW_MAX_OPACITY` をどうしたか。
7. 実際に描く FPS はどう決まるか。居眠り中の 10 FPS は上限 45 でどうなるか。
