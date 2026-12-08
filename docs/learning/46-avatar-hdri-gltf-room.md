# 46 アバターの舞台 PR4(HDRI と glTF の部屋)

## 一言で
部屋モードの背景に「360 度の写真(HDRI)」と「3D の部屋(.glb)」を足した(ADR 0122 の PR4、コミット 4a279b5)。要点は**重い素材は読む前・読んだ直後に大きさを確かめて、縮めるか断る**ことと、**トゥーン調(MToon)は映り込みを使わないので、HDRI の雰囲気は環境光の色で伝える**こと。

## 背景
- ノート 45 の続き。PR3 で単色・グラデ・画像まで作った。PR4 は残りの 2 つ
- この PC は VRAM 8GB を LLM と分け合う。4K の HDRI や重い 3D の部屋をそのまま載せると、モデルが載らなくなる
- 用語
  - **HDRI**: 明るさを浮動小数で持つ 360 度の写真(.hdr)。空や部屋を丸ごと背景にできる
  - **equirectangular(正距円筒)**: 球の表面を 1 枚の長方形に広げた形。HDRI の標準
  - **HalfFloat**: 16bit の浮動小数。32bit の半分の容量
  - **glTF / .glb**: 3D の標準形式。.glb は形・材質・画像を 1 ファイルにまとめたもの
  - **ミップマップ**: 遠くで使う縮小版の画像の束。合計で元の 4/3 倍になる
  - **dispose**: three.js の物を GPU から捨てる呼び出し。JS が忘れても VRAM には残る

## しくみ
```
歯車「背景」→ ファイル(単色 / グラデ / ファイル の 3 択)
   │ 拡張子で kindForFile ─▶ image / hdri / glb   (settings の avatarRoomKind)
   ▼
useRoomBackground.ts ─ invoke(read_avatar_room_file) ─ room.rs(6 拡張子・128MB まで)
   ├ hdri ─▶ loadHdri  ─▶ 縮める ─▶ 半精度の DataTexture ─▶ scene.background
   │                      └ 上下の平均色 ─▶ 環境光の空・床(avatarStage.ts)
   └ glb  ─▶ loadRoom  ─▶ 三角形・テクスチャを数える ─▶ 多ければ断る
                          └ avatar_spot が足元に来るよう Group ごと動かす
```

### 1. 歯車は 3 択、種類は拡張子で決める(`BackgroundSection.tsx`)
- 設定の `avatarRoomKind` は solid / gradient / image / hdri / glb の 5 種に増えたが、画面の選択肢は「単色・グラデ・ファイル」の 3 つ
- 「ファイル」を選ぶとダイアログ(`pickRoomFile`)が開き、選んだ拡張子から `kindForFile`(`background.ts`)が種類を決める。ユーザーに「HDRI か 3D か」を聞かない
- 「ファイル」に戻したときは、選んであるファイルの種類に戻す(無ければ image)
- 色の欄は glb のときも出す。部屋の外(窓の外・天井のない所)はグラデを使うから

### 2. HDRI を縮める(`roomLoader.ts` の `loadHdri`、`background.ts`)
1. `HDRLoader` で浮動小数(FloatType)のまま読む。縮める・色を測る計算を JS で書きやすいから
2. `hdriShrinkFactor`: 横が `MAX_HDRI_WIDTH`(2048)以下になる整数 f を出す。4096 なら f=2
3. `downsampleRgba`: f×f 画素の平均で縮める。単純な平均なので速い。試験で **4096×2048 → 2048×1024 に約 0.4 秒**
4. 半精度(HalfFloat)の `DataTexture` にして `EquirectangularReflectionMapping` を指定し、`scene.background` へ。カメラを回すと背景も回る
- 半精度にする理由は 2 つ。VRAM が半分になる。もう 1 つは、32bit 浮動小数のテクスチャは GPU によっては滑らかな拡大縮小(線形補間)ができないこと。後者は**先回りした対策**で、手元の GPU で困ったわけではない(未確認)

### 3. HDRI の雰囲気は環境光の色で伝える(`hdriAmbientColors`)
- MToon は環境マップの映り込みを使わない。HDRI を背景に出しても、アバターは今までの光のままで「背景だけ浮く」
- そこで画像の上半分(空)・下半分(床)の平均色を、`HemisphereLight`(ノート 43)の空の色・床の色に使う
- **明るさはプリセットのまま、色味だけ**。HDRI は明るさの幅が大きく(太陽が極端に明るい)、そのまま使うと白飛びするため
  - いちばん明るい成分を 1 に正規化 → 白へ 3 割寄せる(0.7×色 + 0.3)
- 反映は `avatarStage.ts` で、`StageBackground.ambient` があるときだけプリセットの空・床の色を置き換える。夜の暗さ・時計連動は今までどおり効く

### 4. glTF の部屋(`loadRoom`)
- **.glb 1 ファイルだけ**。外部の画像を参照する .gltf は不可。Rust(`room.rs`)が設定済みのファイル 1 つしか読まないので、参照先を取りに行けない。`room.rs` のテストでも .gltf は拒否を確認
- `GLTFLoader.parseAsync` でバイト列から読む(URL を使わない)
- **avatar_spot**: 部屋の中にこの名前の空のノードを置くと、その位置がアバターの足元、向き(+Z)が正面になる。実装は逆変換: 部屋を包む `Group` に「−yaw の回転」と「目印が原点に来る移動」を掛ける。部屋の中身を直接いじらない。無ければ部屋の原点に立つ
  - 向きは左右(yaw)だけ使う。傾きまで合わせると部屋が斜めになるため
- **歯止め**(`roomBudgetProblem`): 三角形 30 万(アバター約 6 万の 5 倍)、テクスチャ合計 256MB(`textureBytes` = 幅×高さ×4×4/3)。超えたら**読み込んだ物を dispose してから**理由つきで失敗し、歯車に出る
  - 試験で 36 万三角形の球の .glb が断られた
  - テクスチャの大きさは「デコード後の画像サイズ」からの見積もりで、実際の VRAM 使用量とは違いうる
- 部屋に入っているライトは捨て、アバターと同じ照明で照らす(時間帯の変化をそろえるため)。将来案は `FUTURE_IDEAS.md` の「部屋の明かりを使う」。`loadRoom` の中で、読み込んだ部屋をたどって `isLight` のものを `removeFromParent()` で外している(glTF の明かりは KHR_lights_punctual という拡張で入っている)

### 5. 捨てる(`stageBackground.ts`・`useRoomBackground.ts`)
- 背景を替える/`dispose` のとき、前のテクスチャと部屋の geometry・material・texture を `disposeObject` で捨てる
- 読んでいる最中に設定が替わった(effect が `cancelled`)・舞台がまだ無い・透明モードに戻った、のときも、**渡された素材を捨てる**(`discard`)。捨てないと読み終えた素材が誰にも持たれず VRAM に残る
- React の effect の cleanup で `cancelled` を立てる作りは PR3 と同じ

### 6. Rust と CI
- `room.rs`: 拡張子は 6 つ(png・jpg・jpeg・webp・hdr・glb)、上限は 64MB → **128MB**(4K HDRI が約 50MB、小さな部屋の .glb が入る大きさ)。三角形などの細かい上限は読んだ後にフロントで確かめる
- フロントの `ROOM_FILE_EXTENSIONS` と Rust の `EXTENSIONS` は手で同じにしてある(ずれると片方で弾かれる。PR3 と同じ)
- CI は .hdr・.exr・.glb を git に入れさせない(PR3 で足した)。素材は `persona_private\backgrounds\` のように git の外に置く

## やってみる
リポジトリ直下で 1 行ずつ(PowerShell)。

```
cd app
npx vitest run src/features/avatar/scene/background.test.ts
npm run lint
cd src-tauri
cargo test room
```

- アプリで: 歯車 → 背景 →「ファイル」で .hdr を選ぶ。カメラ(Ctrl+左ドラッグ)を回すと背景も回り、アバターの光の色味が変わるか
- .glb を選ぶ。中に `avatar_spot` を置いたもの/置かないものでアバターの立つ位置が変わるか
- 三角形が 30 万を超える .glb を選び、歯車にメッセージが出てグラデで描き続けるか
- ファイルを選び直して別の種類に替え、タスクマネージャで VRAM が増え続けないか(dispose の確認。未確認)

## ハマりどころ
- **(先回りした対策)4K HDRI が重い。** 8GB の VRAM では厳しいと見て、最初から 2K に縮めた。4096 だと VRAM は約 4 倍
- **トゥーン調で HDRI が効かない。** MToon は映り込みを使わないので、背景を HDRI にしても体の光は変わらない。環境光の色に変換して解決
- **(先回りした対策)明るい HDRI で白飛び。** 色味だけ取り出し(最大成分で正規化)、明るさはプリセットに任せた
- **外部ファイル参照の .gltf は読めない。** Rust が設定済みのファイル 1 つしか返さないため。.glb に限った
- **読み込み途中で設定が替わると素材が残る。** cancelled のときも dispose する(`discard`)
- **未確認:** 実機(Windows)での HDRI の見え方と .exr(今は読めない。FUTURE_IDEAS 側)、半精度が必要な GPU があるか、テクスチャ見積もりと実 VRAM の差

## 確認問題
1. HDRI の背景に加えて、空と床の平均色を環境光に使うのはなぜか。明るさをプリセットのままにするのはなぜか。
2. HDRI を縮める f はどう決まるか。4096×2048 ならどうなるか。
3. .glb だけで .gltf は不可なのはなぜか。
4. `avatar_spot` に合わせるとき、部屋の中身ではなく包む Group を動かすのはなぜか。
5. 三角形 30 万・テクスチャ 256MB の見積もりはどう出すか。超えたとき、読んだ物はどうなるか。
6. 読み込み中に設定が替わったとき、読み終えた素材を捨てるのはなぜか。
