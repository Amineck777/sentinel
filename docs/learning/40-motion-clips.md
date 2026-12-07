# 40 モーションファイル(VRMA・Mixamo)を仕草の代わりに再生する

## 一言で

手続きで動く仕草(ノート 36〜39)は変えず、**同じ名前のモーションファイルがあれば、その上に重ねて再生する**(ADR 0121 PR5)。
素材が無くても全部の仕草は動く。ファイルは設定した「モーションフォルダ」に置き、git には入れない。

## 背景

- 手続きの仕草は軽くて確実だが、手で作った動きや配布モーションの質感には届かない
- VRMA(VRM 用のアニメーション形式)や Mixamo(無料の人型モーション。FBX 形式)を使いたい
- ただし素材は再配布できないものが多い。git に入れられないので、「あれば使う、無くても困らない」形にした
  - CI で `.vrma` / `.fbx` が追跡されていたら落とす
  - 見た目の確認は AliciaSolid(VRM 0.x)と Seed-san(VRM 1.0)に、three-vrm の `test.vrma` と three.js の例の Samba Dancing.fbx を当て、headless Chromium で撮って行った。素材は入れていない

## しくみ

```
フォルダ(設定で選ぶ) ──Rust motions.rs──> ファイル名の一覧 / 中身
  → clipMap.ts resolveMotions(ファイル名, motions.yaml)  → 仕草ごとのファイル
  → clips.ts loadClip(VRMA)/ mixamoClip(FBX)             → 骨の回転だけのクリップ
  → avatarStage.setMotions → ClipPlayer

毎フレーム(avatarStage.ts)
  begin(t)  : クリップが触る骨を identity に戻す・終わったアクションを止める
  手続きの動き(呼吸・手を組む・視線…)を当てる
  apply(t, dt, 待機ポーズを出してよいか) : mixer を進め、自分で slerp して混ぜる
```

### 1. どのファイルをどの仕草に(`motion/clipMap.ts`)

- 優先順:`motions.yaml` の「仕草名: ファイル名」→ 仕草名と同じファイル名 → 同名なら `.vrma` が `.fbx` より先(VRM 用に作られていて変換が要らない)。大文字小文字は無視
- `motions.yaml` は YAML の部品を足さず、1 行形式だけを自前で読む(`parseMapping`)。書き間違いは `problems` として歯車の画面に出す
- 純粋関数(`resolveMotions`)にしたので、歯車(使われ方の一覧)とアバター窓(実際の再生)が同じ答えを出す

### 2. 読み込み(`motion/clips.ts`)

- **VRMA**:`@pixiv/three-vrm-animation` の `createVRMAnimationHumanoidTracks` で、**回転のトラックだけ**取る。腰の位置(窓の中で体が動いてしまう)・表情・視線は捨てる。表情は `face.ts`、視線は `gaze.ts` が持っていて取り合いになるため
- **Mixamo FBX**:three-vrm の公式例 `loadMixamoAnimation` と同じ変換
  - Mixamo の骨名 → VRM の骨名の対応表
  - 回転は「親の基準の向き × Mixamo の回転 × 自分の基準の向きの逆」で、Mixamo の骨の向きを VRM の正規化ボーン(ノート 04)の向きへ直す
  - VRM 0.x はモデルを `rotateVRM0` で 180 度回しているので、x・z 成分の符号を反転する(ノート 37 の axisSign と同じ理由)

### 3. 混ぜ方(`ClipPlayer`)

`AnimationMixer` の重み(weight)は使わない。

- 重みが 1 未満だと、three.js の PropertyMixer は「**読み込み時の姿勢(バインド時の元の値)**」と混ぜる。直前に当てた手続きの姿勢とは混ざらない。呼吸や組んだ手が消えて、元の姿勢に引っ張られる
- 代わりに:手続きを当てた後に骨の向きを覚える → mixer を重み 1 で進める → 覚えた向きとクリップの向きを自分で slerp(球面補間)する
- 頭・首は 0.7、胸は 0.85 までにとどめる(`CLIP_KEEP`)。クリップ再生中も視線と呼吸が少し残る
- 入り 0.3 秒・抜け 0.4 秒(`CLIP_FADE_IN`/`CLIP_FADE_OUT`)。短いクリップは `oneShotWeight` が比例して縮める

### 4. 毎フレームの順番(`avatarStage.ts`)

- `begin`:クリップが触る骨を回転なし(正規化ボーンの基準 = identity)に戻す。これをしないと、脚など手続きが触らない骨が**クリップの最後の姿勢のまま**残る
- 終わったアクションの停止も `begin` で行う。停止すると three.js が骨を元の値に戻すので、手続きを当てる前に済ませる必要がある
- `apply` は手続きの後

### 5. 待機ポーズ(idle)

- `idle` クリップは繰り返し再生し、`BASE_CLIP_STATES` の状態(手を組む状態)で、かつ重心移動などの待機の動きが再生中でないときだけ出す
- 考え中の顎に手、のような姿勢は手続きのものなので、クリップを引っ込めて手続きに戻す。出し入れは指数で滑らかにする

### 6. Rust 側(`app/src-tauri/src/motions.rs`)

- 読むのは「設定したフォルダの直下の `.vrma` / `.fbx`」だけ
- 引数はファイル名だけ。区切り文字や `..` を断る。任意のファイルを読ませないため(`read_avatar_model` と同じ考え)
- 歯車は `MotionFolderSection.tsx`。開発サーバー(`app/vite.config.ts` の `localMotions`)は `SENTINEL_AVATAR_MOTIONS` のフォルダを `/__avatar/motions/` で配る

## やってみる

```powershell
# app/.env.local に置き場所を書く(開発サーバー用)
Add-Content app\.env.local "SENTINEL_AVATAR_MOTIONS=C:\motions"
# 例:bow.vrma を置けば bow の仕草が置き換わる。無ければ手続きのまま
cd app; npm test -- clips
cd app; npm run tauri dev
```

歯車の「モーションフォルダ」で選ぶと、仕草ごとの使われ方と読み込み結果が見える。`motions.yaml` には `wave: Samba Dancing.fbx` のように 1 行ずつ書く。

## ハマりどころ

- **重みで混ぜたら手続きの動きが消えた**:`AnimationMixer` の重み 1 未満は、バインド時の元の値と混ざる。→ 自分で slerp(上の 3)
- **脚がクリップ最後の姿勢のまま固まる**:手続きが触らない骨は、誰も戻さない。→ `begin` で identity に戻す
- **止めたら骨が跳ねる**:停止時に three.js が骨を元の値に戻す。手続きの後に止めると上書きされるので、止めるのも `begin`
- **VRM 0.x で左右・前後が逆**:x・z の符号反転が必要(axisSign と同じ)

## 未対応

- フォルダの見張り(ファイルを入れ替えたら選び直しが必要)
- クリップの腰の位置・表情(意図的に捨てている。理由は上の 2)

## 確認問題

1. 素材が git に入っていなくても全部の仕草が動くのはなぜ?
2. VRMA から取らないトラックは何で、なぜ?
3. `AnimationMixer` の重みを使わず、自分で slerp するのはなぜ?
4. `begin` で骨を identity に戻す理由を 2 つ挙げて。
5. `motions.yaml` が無く、`bow.vrma` と `bow.fbx` がある場合、どちらが使われる?
