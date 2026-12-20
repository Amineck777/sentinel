// three.js + three-vrm でアバターを描く「舞台」。React からは命令(load / setEmotion / speak / setState)だけ呼ぶ。
// 描画ループ・瞬き・口パク・表情・状態ごとの仕草はここで毎フレーム合成する(ADR 0109 / 0114)。
//
// 動きの計算は部品に分けてある(設計の健康診断 2026-11-30 の M3。学習ノート 25)。
// 部品は時刻を受け取って値を返すだけで、three.js を知らない。舞台は毎フレームそれらを呼んで VRM に当てる。
//   blink.ts まばたき / mouth.ts 口パク / gaze.ts 視線と頭の向き / pose.ts 呼吸・揺れ・傾き・うなずき /
//   face.ts 表情の目標 / outfit.ts 衣装の部位 / smooth.ts 滑らかに近づける計算 /
//   motion/ 腕と指(armPoses.ts 状態ごとの手の置き場所・ik.ts 腕の IK・armRig.ts 骨に当てる。ADR 0121)
//   scene/ 舞台(lighting.ts 照明の値・stageLights.ts 光と足元の影・renderBudget.ts 描画の重さの歯止め・
//          camera.ts 構図と見る向き。ADR 0122)
//
// 1 フレームで骨に当てる順(ADR 0121 の「層」): 体幹(背骨・胸・頭)→ 腕と指 → 視線・表情。
// 腕は体幹の後に合わせるので、胸が傾いても組んだ手が体に付いていく
//
// 動きは「いつも重ねる層」と「状態ごとの層」の足し算(学習ノート 07):
//   いつも: 呼吸・体の揺れ・ランダムなまばたき・視線(マウスを目で追う)
//   状態:   聞いている=少し前のめりでときどきうなずく / 考え中=首をかしげて斜め上を見る /
//           話し中=文の切れ目でうなずく / 居眠り=あくびの後に目を閉じてうつむく / 困り=うつむいて悲しげ
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { VRM, VRMLoaderPlugin, VRMUtils } from "@pixiv/three-vrm";
import { Blinker } from "./blink";
import type { AvatarState } from "./cueChannel";
import { expressionSpeed, faceTargets, type Emotion } from "./face";
import { Gaze, type Look } from "./gaze";
import type { Segment } from "./lipsync";
import { Mouth } from "./mouth";
import { VoiceRing, levelFromMouth, type RingMotion } from "./scene/voiceRing";
import { applyHiddenParts, collectParts, type Parts } from "./outfit";
import { Posture, type TouchMotion } from "./pose";
import {
  classifyPoint,
  isHairMaterialName,
  TOUCH_BONES,
  type BoneMap,
  type TouchPart,
} from "./touchParts";
import { approach } from "./smooth";
import { ArmRig } from "./motion/armRig";
import type { IdlePose } from "./motion/armPoses";
import { IdleLife, type IdleActionName } from "./motion/idleLife";
import { GESTURES, type GestureName } from "./motion/gestures";
import { ClipPlayer, loadClip } from "./motion/clips";
import type { ClipName } from "./motion/clipMap";
import {
  DEFAULT_LIGHT_CUSTOM,
  resolveLight,
  type LightCustom,
  type LightPreset,
} from "./scene/lighting";
import {
  DEFAULT_FPS_CAP,
  effectiveFps,
  FpsMeter,
  FrameTimer,
  HIT_ALPHA,
  renderPixelRatio,
} from "./scene/renderBudget";
import { StageLights } from "./scene/stageLights";
import { StageBackground, type BackgroundSpec } from "./scene/stageBackground";
import { backgroundBrightness } from "./scene/background";
import {
  DEFAULT_VIEW,
  framePreset,
  orbitPosition,
  type BodyHeights,
  type CameraPreset,
  type CameraView,
} from "./scene/camera";

// 表情の名前は face.ts へ移した。AvatarApp などはこれまでどおりここから読める
export { EMOTIONS, type Emotion } from "./face";

export interface ModelInfo {
  title: string;
  author: string;
  specVersion: "0.x" | "1.0";
  expressions: string[];
  /** 衣装の部位(マテリアル名)。モデルの中に出てくる順。輪郭線用の「(Outline)」はまとめてある */
  parts: string[];
}

/**
 * 状態ごとの描画の頻度(fps)。待機中や居眠り中は GPU を休ませる(8GB の VRAM で LLM と同居するため)。
 * 実際に描く fps は、これと歯車の「FPS の上限」(fpsCap、既定 45)の小さいほう(ADR 0122)
 */
const FPS: Record<AvatarState, number> = {
  idle: 30,
  listening: 60,
  thinking: 30,
  speaking: 60,
  sleeping: 10,
  drowsy: 15,
  excited: 30,
  error: 15,
};

/** モーションフォルダから読んだ 1 ファイル(AvatarApp が Rust か開発サーバーから読んで渡す) */
export type MotionSource = { name: ClipName; file: string; data: ArrayBuffer };
/** 読めたか。error が null なら読めた */
export type MotionLoadResult = { name: ClipName; file: string; error: string | null };

/** 待機ポーズのファイル(idle)を出す状態。ほかの状態は手続きの姿勢(顎に手など)のほうが合う */
const BASE_CLIP_STATES = new Set<AvatarState>([
  "idle",
  "listening",
  "speaking",
  "excited",
  "drowsy",
]);

export class AvatarStage {
  private readonly renderer: THREE.WebGLRenderer;
  private readonly scene = new THREE.Scene();
  private readonly camera: THREE.PerspectiveCamera;
  private lastTime = performance.now();
  private readonly resizeObserver: ResizeObserver;
  private vrm: VRM | null = null;
  /** 衣装の部位(outfit.ts)。モデルを読むたびに作り直す */
  private parts: Parts = new Map();
  private frame = 0;
  private elapsed = 0;

  // 表情
  private emotion: Emotion = "neutral";
  private emotionWeight = 1;
  private readonly current = new Map<string, number>();

  // 動きの部品
  private readonly blinker = new Blinker();
  private readonly mouth = new Mouth();
  private readonly gaze = new Gaze();
  private readonly posture = new Posture();
  /** 腕と指(motion/armRig.ts)。モデルを読むたびに作り直す */
  private arms: ArmRig | null = null;
  /** 待機ポーズ(歯車の「待機ポーズ」)。手を前で組む / 腕を下ろす */
  idlePose: IdlePose = "folded";
  /** 重心移動と、待機中のときどきの仕草(motion/idleLife.ts) */
  private readonly life = new IdleLife();
  /**
   * 骨の x・z 回転の向き。VRM 0.x は読み込み時に体ごと 180 度回す(rotateVRM0)ので、
   * 正規化された骨の x 軸・z 軸が 1.0 と逆を向く。1.0 の向きで書いた角度に、この符号を掛けて当てる
   * (掛けないと、VRM 0.x では「うつむく」が「上を向く」になる。ADR 0121 PR2 で直した)
   */
  private axisSign = 1;
  /** モーションファイルのクリップ(motion/clips.ts)。モデルを読むたびに作り直す */
  private clips: ClipPlayer | null = null;
  /** 前のフレームのときどきの仕草の名前(始まった瞬間を知るため) */
  private lastLifeAction: string | null = null;
  /** 読み込んだモーションファイルの中身。モデルを替えたら、これから作り直す */
  private motionSources: MotionSource[] = [];

  // 状態
  private state: AvatarState = "idle";
  private stateSince = 0;

  // 視線: マウスカーソル(キャンバス上の割合。-1〜1、外なら絶対値が 1 を超える)
  followCursor = true;
  private cursor: Look | null = null;
  /** 目が見る点(VRM の lookAt の的)。gaze.ts が決めた方向へ毎フレーム寄せる */
  private readonly lookTarget = new THREE.Object3D();

  // クリック透過のための当たり判定(描いた直後の 1 画素の不透明度を読む)
  private probe: { x: number; y: number } | null = null;
  private probeHit = false;
  private sinceRender = 1;

  // 舞台(ADR 0122)
  /** 主光源・環境光・足元の影 */
  private readonly lights: StageLights;
  /** 歯車の「照明」。auto なら時計に合わせて変わる */
  private lightPreset: LightPreset = "auto";
  private lightCustom: LightCustom = DEFAULT_LIGHT_CUSTOM;
  /** 時計連動の光を最後に計算した時刻(ミリ秒)。毎フレームではなく 30 秒ごとに計算し直す */
  private lightCheckedAt = 0;
  /** 歯車の「FPS の上限」 */
  fpsCap = DEFAULT_FPS_CAP;
  /** 実際に描いた回数(試験パネルの「いまの FPS」) */
  private readonly fpsMeter = new FpsMeter();
  /** 1 フレームの計算と描く命令にかかった時間(試験パネル) */
  private readonly frameTimer = new FrameTimer();
  /** 背景(透明モード / 部屋モード。scene/stageBackground.ts) */
  private readonly background: StageBackground;
  /** 足元の声の輪(ADR 0128 PR2。scene/voiceRing.ts)。全身の構図のときだけ見せる */
  private readonly voiceRing: VoiceRing;
  private voiceRingEnabled = true;
  /** マイクの音量 0〜1(聞いている間、チャット窓から届く)。声の輪の棒の伸びに使う */
  micLevel = 0;
  /** カメラの構図(全身・バストアップ・顔)と、そこからの見る向き(scene/camera.ts) */
  private cameraPreset: CameraPreset = "full";
  private cameraView: CameraView = DEFAULT_VIEW;
  /** 構図を決める骨の高さ。モデルを読んだときに T ポーズで測る。モデルが無ければ標準的な身長 */
  private body: BodyHeights = { head: 1.45, neck: 1.35, chest: 1.15, foot: 0 };
  /**
   * 頭のてっぺんの画面上の高さ(キャンバス上端からの CSS ピクセル)が変わったら呼ぶ。
   * 吹き出しを頭の上に出すため(カメラで寄ったり回したりすると頭の位置が変わる)
   */
  onHeadTop: ((y: number) => void) | null = null;
  private lastHeadTop = Number.NaN;

  constructor(private readonly canvas: HTMLCanvasElement) {
    // alpha: true で背景を透明にしておく(後で透明・枠なしの Tauri 窓に載せるため)
    this.renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
    // 高 DPI の画面でも描く解像度の倍率は 1.5 まで(4K 画面で画素が何倍にも増えるのを防ぐ。ADR 0122)
    this.renderer.setPixelRatio(renderPixelRatio(window.devicePixelRatio));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;

    // カメラの位置は applyCamera が構図(全身など)と見る向きから決める。
    // 回す・寄るは AvatarApp がホイールと Ctrl+左ドラッグで setCamera を呼ぶ
    // (前は開発用ページだけ OrbitControls を付けていたが、デスクトップと同じ操作にそろえた)
    this.camera = new THREE.PerspectiveCamera(30, 1, 0.1, 50);
    this.applyCamera();

    this.scene.add(this.lookTarget);

    // 光は主光源・環境光・足元の影の 3 つ(scene/stageLights.ts)。値は歯車の「照明」から決める
    this.lights = new StageLights(this.scene);
    this.background = new StageBackground(this.scene);
    this.voiceRing = new VoiceRing(this.scene);
    this.updateLighting(true);

    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(canvas);
    this.resize();
    this.loop();
  }

  async load(url: string): Promise<ModelInfo> {
    const loader = new GLTFLoader();
    loader.register((parser) => new VRMLoaderPlugin(parser));
    const gltf = await loader.loadAsync(url);
    const vrm = gltf.userData.vrm as VRM | undefined;
    if (!vrm) throw new Error("VRM ではありません(glTF に VRM 拡張がない)");

    // 描画を軽くする定番の後処理
    VRMUtils.removeUnnecessaryVertices(gltf.scene);
    VRMUtils.combineSkeletons(gltf.scene);
    // VRM 0.x は向きが逆(-Z 向き)なので、1.0 と同じ向きに回す。1.0 なら何もしない
    VRMUtils.rotateVRM0(vrm);
    vrm.scene.traverse((o) => (o.frustumCulled = false));

    if (this.vrm) {
      this.scene.remove(this.vrm.scene);
      VRMUtils.deepDispose(this.vrm.scene);
    }
    this.vrm = vrm;
    this.scene.add(vrm.scene);
    this.axisSign = vrm.meta.metaVersion === "0" ? -1 : 1;
    // 骨がまだ T ポーズのうちに、腕の長さと向きを覚えさせる(motion/armRig.ts)。
    // 作ったらすぐ一度当てて、最初のフレームから待機ポーズで立たせる
    // 腕や手の骨が欠けたモデルでも表示はできるよう、作れなければ腕は T ポーズのままにする
    try {
      this.arms = new ArmRig(vrm);
      this.arms.update(this.state, this.idlePose, 0);
    } catch (e) {
      this.arms = null;
      console.warn("腕の動きを使えません:", e);
    }
    if (vrm.lookAt) vrm.lookAt.target = this.lookTarget;
    // モーションファイルは骨の向きの合わせ込みがモデルごとに違うので、モデルを替えたら作り直す
    this.clips?.dispose();
    this.clips = new ClipPlayer(vrm);
    void this.buildClips(vrm, this.motionSources);
    this.current.clear();
    this.measureBody(vrm);
    this.applyCamera();
    this.parts = collectParts(vrm.scene);

    const meta = vrm.meta;
    const is0 = meta.metaVersion === "0";
    return {
      title: (is0 ? meta.title : meta.name) ?? "(無題)",
      author: (is0 ? meta.author : meta.authors?.join(", ")) ?? "(不明)",
      specVersion: is0 ? "0.x" : "1.0",
      expressions: vrm.expressionManager?.expressions.map((e) => e.expressionName) ?? [],
      parts: [...this.parts.keys()],
    };
  }

  /**
   * モーションファイルを使う(歯車の「モーションフォルダ」。ADR 0121 PR5)。
   * 同じ名前の仕草は、手続きの動きの代わりにファイルを再生する。空の配列なら手続きの動きだけに戻す。
   * 読めなかったファイルは理由と一緒に返す(試験パネルに出す)
   */
  async setMotions(sources: MotionSource[]): Promise<MotionLoadResult[]> {
    this.motionSources = sources;
    const vrm = this.vrm;
    if (!vrm) return sources.map((m) => ({ name: m.name, file: m.file, error: null }));
    this.clips?.dispose();
    this.clips = new ClipPlayer(vrm);
    return this.buildClips(vrm, sources);
  }

  /** 読み込んだクリップの名前(試験パネル用) */
  get clipNames(): ClipName[] {
    return this.clips?.names ?? [];
  }

  private async buildClips(vrm: VRM, sources: MotionSource[]): Promise<MotionLoadResult[]> {
    const player = this.clips;
    const results: MotionLoadResult[] = [];
    for (const m of sources) {
      try {
        const clip = await loadClip(m.data, m.file, vrm);
        // 読んでいる間にモデルやフォルダが替わったら、古いクリップは捨てる
        if (this.clips !== player || !player) return results;
        player.set(m.name, clip);
        results.push({ name: m.name, file: m.file, error: null });
      } catch (e) {
        console.warn(`モーション ${m.file} を読めませんでした:`, e);
        results.push({ name: m.name, file: m.file, error: String(e) });
      }
    }
    return results;
  }

  /**
   * 照明を変える(歯車の「照明」。ADR 0122)。preset が auto なら、この後は時計に合わせて自動で変わる
   */
  setLighting(preset: LightPreset, custom: LightCustom): void {
    this.lightPreset = preset;
    this.lightCustom = custom;
    this.updateLighting(true);
  }

  /**
   * カメラの構図と見る向きを変える(歯車・右クリックメニューの「カメラ」、ホイール、Ctrl+左ドラッグ)。
   * 範囲の制限は呼ぶ側で clampView してから渡す
   */
  setCamera(preset: CameraPreset, view: CameraView): void {
    this.cameraPreset = preset;
    this.cameraView = view;
    this.updateRingVisibility();
    this.applyCamera();
  }

  /** 足元の声の輪を出すか(歯車「声の輪を出す」。ADR 0128 PR2) */
  set voiceRingOn(on: boolean) {
    this.voiceRingEnabled = on;
    this.updateRingVisibility();
  }

  /** 声の輪の色(テーマの --accent と --warn)と動きの量(歯車「HUD の動き」) */
  setVoiceRingStyle(accent: string, warn: string, motion: RingMotion): void {
    this.voiceRing.setColor(accent, warn);
    this.voiceRing.motion = motion;
  }

  /** 顔・胸から上の構図では足元が写らないので、輪は全身のときだけ出す */
  private updateRingVisibility(): void {
    // コンストラクタの applyCamera より前に呼ばれることがあるので、作る前なら何もしない
    if (this.voiceRing)
      this.voiceRing.visible = this.voiceRingEnabled && this.cameraPreset === "full";
  }

  /** 足元の丸影を出すか(歯車の「足元の影」) */
  set groundShadow(on: boolean) {
    this.lights.shadowVisible = on;
  }

  /**
   * 描画の様子(試験パネル用)。fps は直近 1 秒に実際に描いた回数、triangles は 1 フレームの三角形の数、
   * textures・geometries は GPU に載せている数(VRAM を食う元)
   */
  get stats(): {
    fps: number;
    cap: number;
    calcMs: number;
    drawMs: number;
    triangles: number;
    textures: number;
    geometries: number;
  } {
    const info = this.renderer.info;
    return {
      fps: this.fpsMeter.fps,
      calcMs: this.frameTimer.calcMs,
      drawMs: this.frameTimer.drawMs,
      cap: effectiveFps(FPS[this.state], this.fpsCap),
      triangles: info.render.triangles,
      textures: info.memory.textures,
      geometries: info.memory.geometries,
    };
  }

  /**
   * 光の値を計算し直して当てる。時計連動は分単位でしか変わらないので、force でなければ 30 秒に 1 回だけ
   */
  private updateLighting(force = false): void {
    const now = Date.now();
    if (!force && (this.lightPreset !== "auto" || now - this.lightCheckedAt < 30_000)) return;
    this.lightCheckedAt = now;
    let light = resolveLight(this.lightPreset, this.lightCustom, new Date(now));
    // HDRI の背景なら、環境光の空・床の色は HDRI から取った色にする(明るさはプリセットのまま)
    const amb = this.background.ambient;
    if (amb) light = { ...light, skyColor: amb.sky, groundColor: amb.ground };
    this.lights.apply(light);
    // 部屋モードの背景も、光に合わせて夜は暗くする
    this.background.setBrightness(backgroundBrightness(light.keyIntensity, light.ambientIntensity));
  }

  /** 背景を替える(歯車・右クリックメニューの「背景」。ADR 0122 PR3) */
  setBackground(spec: BackgroundSpec): void {
    this.background.apply(spec);
    this.updateLighting(true);
  }

  /** 衣装の部位ごとの表示/非表示。names に入っている部位だけ隠し、それ以外は表示に戻す(outfit.ts) */
  setHiddenParts(names: Iterable<string>): void {
    applyHiddenParts(this.parts, names);
  }

  setEmotion(emotion: Emotion, weight = 1): void {
    this.emotion = emotion;
    this.emotionWeight = weight;
  }

  /** 状態を変える。仕草はここから滑らかに移る */
  setState(state: AvatarState): void {
    if (state === this.state) return;
    this.state = state;
    this.stateSince = this.elapsed;
    this.posture.enter(state, this.elapsed);
  }

  /** まばたきするか(設定の「まばたき」) */
  get blinkEnabled(): boolean {
    return this.blinker.enabled;
  }
  set blinkEnabled(on: boolean) {
    this.blinker.enabled = on;
  }

  /** 小さくうなずく(送信した瞬間・文の切れ目) */
  nod(): void {
    this.posture.nod(this.elapsed);
  }

  /** 触れたときの小さな動き(pose.ts の TouchMotion) */
  playMotion(motion: TouchMotion): void {
    this.posture.play(motion, this.elapsed);
  }

  /** 待機中のときどきの仕草を出すか(歯車の「待機中のときどきの仕草」) */
  set idleActionsEnabled(on: boolean) {
    this.life.enabled = on;
  }

  /** ときどきの仕草をすぐに再生する(試験パネル用) */
  playIdleAction(name: IdleActionName): void {
    // ファイルがあればそちらを再生する(手続きの仕草は下で動いても、クリップに隠れる)
    if (this.clips?.play(name, this.elapsed)) this.life.deferIdle(this.elapsed);
    else this.life.play(name, this.elapsed);
  }

  /**
   * 会話の仕草を出す(motion/gestures.ts)。うなずきはこれまでの小さなうなずき(pose.ts)を使う。
   * 出すかどうか(量・間隔)は呼ぶ側の GestureGate が決めてから呼ぶ
   */
  playGesture(name: GestureName): void {
    // 同じ名前のモーションファイルがあれば、そちらを再生する(PR5)
    if (this.clips?.play(name, this.elapsed)) this.life.deferIdle(this.elapsed);
    else if (name === "nod") this.posture.nod(this.elapsed);
    else this.life.playGesture(GESTURES[name], this.elapsed);
  }

  /** 撫でられている間は頭を手のほうへ少し傾ける */
  setPetting(on: boolean): void {
    this.posture.petting = on;
  }

  /**
   * キャンバスの点(左上からの CSS ピクセル)で触れた部位(アバターに触れる機能。touchParts.ts)。
   * カメラからその点へ光線を飛ばし、体に当たった点にいちばん近い骨で決める。
   * 光線が当たらない(輪郭の数 px など、画素だけ当たった)ときは、頭の骨より上なら頭、それ以外は「体」
   */
  pickPart(x: number, y: number): TouchPart {
    return this.partAt(x, y, false) ?? "body";
  }

  /**
   * マウスを乗せている部位(手のカーソルを選ぶため。touchCursor.ts)。体に光線が当たらなければ null。
   * 光線の計算は重めなので、呼ぶ側で間引く(AvatarApp は 80 ミリ秒に1回)
   */
  hoverPart(x: number, y: number): TouchPart | null {
    return this.partAt(x, y, true);
  }

  /** 点 (x, y) の部位。strict なら、光線が体に当たらないとき null(画素だけの当たりは見ない) */
  private partAt(x: number, y: number, strict: boolean): TouchPart | null {
    const vrm = this.vrm;
    if (!vrm) return strict ? null : "body";
    const w = this.canvas.clientWidth || 1;
    const h = this.canvas.clientHeight || 1;
    const ndc = new THREE.Vector2((x / w) * 2 - 1, 1 - (y / h) * 2);
    this.raycaster.setFromCamera(ndc, this.camera);
    // 揺れもの(髪・スカート)の位置は毎フレーム変わるので、押した瞬間の姿で調べる
    vrm.scene.updateMatrixWorld(true);
    const hits = this.raycaster.intersectObject(vrm.scene, true);
    // 衣装で隠した部位(マテリアルの visible = false)には当たらないことにする
    const hit = hits.find((it) => this.materialOf(it)?.visible !== false);

    const bones: BoneMap = {};
    const v = new THREE.Vector3();
    for (const name of TOUCH_BONES) {
      // 位置は実際に体を動かしている骨(raw)から読む。normalized は姿勢を書き込むための写し
      const node = vrm.humanoid.getRawBoneNode(name);
      if (node) {
        node.getWorldPosition(v);
        bones[name] = { x: v.x, y: v.y, z: v.z };
      }
    }

    if (!hit) {
      if (strict) return null;
      // 光線は外れたが画素は当たった: 頭の骨の画面上の高さで大まかに分ける
      const head = bones.head;
      if (!head) return "body";
      const sy = new THREE.Vector3(head.x, head.y, head.z).project(this.camera).y;
      return ndc.y > sy ? "head" : "body";
    }
    const p = hit.point;
    const material = this.materialOf(hit);
    return classifyPoint(
      { x: p.x, y: p.y, z: p.z },
      bones,
      isHairMaterialName(material?.name ?? ""),
    );
  }

  private readonly raycaster = new THREE.Raycaster();

  /** 光線が当たった面のマテリアル(1つのメッシュが複数持つときは、当たった面の組のもの) */
  private materialOf(hit: THREE.Intersection): THREE.Material | undefined {
    const mesh = hit.object as THREE.Mesh;
    if (!Array.isArray(mesh.material)) return mesh.material;
    const index = hit.face?.materialIndex ?? 0;
    return mesh.material[index];
  }

  /** マウスカーソルの位置(キャンバス左上からの CSS ピクセル)。null なら正面を見る */
  setCursor(pos: { x: number; y: number } | null): void {
    if (!pos) {
      this.cursor = null;
      return;
    }
    const w = this.canvas.clientWidth || 1;
    const h = this.canvas.clientHeight || 1;
    this.cursor = { x: (pos.x / w) * 2 - 1, y: 1 - (pos.y / h) * 2 };
  }

  /**
   * その位置に体が描かれているか(クリック透過の判定)。直前に描いたフレームの結果を返すので、
   * 呼ぶたびに位置を覚えておき、次のフレームで読む(数十ミリ秒の遅れは気にならない)
   */
  hitTest(x: number, y: number): boolean {
    this.probe = { x, y };
    return this.probeHit;
  }

  /** 文字列から口パクを再生する。戻り値は再生にかかる秒数 */
  speak(text: string, moraSec?: number): number {
    return this.mouth.speak(text, this.elapsed, moraSec);
  }

  /** 時刻つきの口の並びをいまから再生する(声と一緒に。TTS が作ったタイムラインを渡す) */
  speakTimeline(timeline: Segment[]): void {
    this.mouth.play(timeline, this.elapsed);
  }

  /** 口パクを止めて口を閉じる */
  stopSpeaking(): void {
    this.mouth.stop();
  }

  /** 音声要素の音量で口を動かす(声の中身は見ずに「大きさ → 口の開き」だけ) */
  attachAudio(analyser: AnalyserNode | null): void {
    this.mouth.attachAudio(analyser);
  }

  dispose(): void {
    cancelAnimationFrame(this.frame);
    this.resizeObserver.disconnect();
    this.lights.dispose();
    this.background.dispose();
    if (this.vrm) VRMUtils.deepDispose(this.vrm.scene);
    this.voiceRing.dispose();
    this.renderer.dispose();
  }

  /**
   * 構図を決める骨の高さを測る(読み込んだ直後の T ポーズで)。
   * 胸の骨が無いモデルは背骨、首の骨が無いモデルは頭から少し下を使う
   */
  private measureBody(vrm: VRM): void {
    vrm.scene.updateMatrixWorld(true);
    const y = (name: Parameters<typeof vrm.humanoid.getNormalizedBoneNode>[0]) =>
      vrm.humanoid.getNormalizedBoneNode(name)?.getWorldPosition(this.tmpVec).y;
    const head = y("head") ?? 1.45;
    const neck = y("neck") ?? head - 0.1;
    const chest = y("upperChest") ?? y("chest") ?? y("spine") ?? head - 0.3;
    const foot = Math.min(y("leftFoot") ?? 0.08, y("rightFoot") ?? 0.08) - 0.08;
    this.body = { head, neck, chest, foot: Math.min(0, foot) };
  }

  /** 構図と見る向きから、カメラの位置と向きを決めて当てる(scene/camera.ts) */
  private applyCamera(): void {
    const { targetY, distance } = framePreset(this.cameraPreset, this.body, this.camera.fov);
    const [x, y, z] = orbitPosition(targetY, distance, this.cameraView);
    this.camera.position.set(x, y, z);
    this.camera.lookAt(0, targetY, 0);
    this.lastHeadTop = Number.NaN; // 吹き出しの位置を次のフレームで知らせ直す
  }

  /**
   * 頭のてっぺん(頭の骨の少し上)を画面に写した高さを、変わったときだけ onHeadTop で知らせる。
   * 2px 未満の揺れ(呼吸・うなずき)では知らせない(吹き出しがぷるぷる動かないように)
   */
  private reportHeadTop(vrm: VRM): void {
    if (!this.onHeadTop) return;
    const head = vrm.humanoid.getRawBoneNode("head");
    if (!head) return;
    const p = head.getWorldPosition(this.tmpVec);
    p.y += 0.14;
    p.project(this.camera);
    const y = ((1 - p.y) / 2) * (this.canvas.clientHeight || 1);
    if (Math.abs(y - this.lastHeadTop) < 2) return;
    this.lastHeadTop = y;
    this.onHeadTop(y);
  }

  private resize(): void {
    const w = this.canvas.clientWidth || 1;
    const h = this.canvas.clientHeight || 1;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.background.resize(w / h);
    this.camera.updateProjectionMatrix();
    this.lastHeadTop = Number.NaN; // 窓の高さが変わると頭の画面上の位置も変わる
  }

  private loop = (): void => {
    this.frame = requestAnimationFrame(this.loop);
    const now = performance.now();
    const dt = Math.min((now - this.lastTime) / 1000, 0.1);
    this.lastTime = now;
    // 窓が隠れているときは描かない。状態ごとの fps と歯車の上限の、小さいほうより速くは描かない
    this.sinceRender += dt;
    const fps = effectiveFps(FPS[this.state], this.fpsCap);
    if (document.hidden || this.sinceRender < 1 / fps - 0.004) return;
    const step = Math.min(this.sinceRender, 0.1);
    this.sinceRender = 0;
    this.elapsed += step;
    const t0 = performance.now();
    if (this.vrm) {
      this.animate(this.vrm, step);
      this.reportHeadTop(this.vrm);
    }
    this.updateLighting();
    const t1 = performance.now();
    this.renderer.render(this.scene, this.camera);
    this.frameTimer.add(t1 - t0, performance.now() - t1);
    this.fpsMeter.tick(now);
    this.readProbe();
  };

  private readonly pixel = new Uint8Array(4);
  private readProbe(): void {
    if (!this.probe) return;
    const gl = this.renderer.getContext();
    const dpr = this.renderer.getPixelRatio();
    const x = Math.floor(this.probe.x * dpr);
    const y = Math.floor(gl.drawingBufferHeight - this.probe.y * dpr);
    if (x < 0 || y < 0 || x >= gl.drawingBufferWidth || y >= gl.drawingBufferHeight) {
      this.probeHit = false;
    } else {
      // 描いた直後なら preserveDrawingBuffer なしでも読める
      gl.readPixels(x, y, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, this.pixel);
      // 足元の影(薄い)では当たらないよう、しきい値は影の濃さより上にしてある(renderBudget.ts)
      this.probeHit = this.pixel[3] > HIT_ALPHA;
    }
  }

  /** 1フレームぶん: 部品から値をもらい、表情・骨・目の的に当てる */
  private animate(vrm: VRM, dt: number): void {
    const t = this.elapsed;
    const em = vrm.expressionManager;
    if (em) {
      const targets = faceTargets({
        state: this.state,
        emotion: this.emotion,
        emotionWeight: this.emotionWeight,
        t,
        sinceState: t - this.stateSince,
        blink: () => this.blinker.weight(t),
        mouth: () => this.mouth.weights(t),
      });
      for (const [preset, target] of targets) {
        const name = this.resolveExpression(vrm, preset);
        if (!name) continue;
        const speed = expressionSpeed(preset, this.state);
        const value = approach(this.current.get(name) ?? 0, target, speed, dt);
        this.current.set(name, value);
        em.setValue(name, value);
      }
    }

    // クリップが動かした骨を戻してから、手続きの動きを当てる(motion/clips.ts の begin)
    this.clips?.begin(t);
    // 頭は前のフレームまでの視線の向きを使う(視線は姿勢のあとに更新する)
    const bones = this.posture.update(this.state, t, dt, this.gaze.yaw, this.gaze.pitch);
    // 重心移動と、待機中のときどきの仕草(触れ合いの動きの最中は始めない)
    const life = this.life.update(this.state, t, dt, this.posture.busy);
    const h = vrm.humanoid;
    // x・z の回転は VRM 0.x で向きが逆になるので、符号を掛けて当てる(axisSign の説明)
    const s = this.axisSign;
    // 腰: 体重を乗せた足の側の腰が上がる。脚は逆に回して、足はまっすぐ下に保つ
    const hips = h.getNormalizedBoneNode("hips");
    if (hips) hips.rotation.set(0, 0, s * life.hipsZ);
    h.getNormalizedBoneNode("leftUpperLeg")?.rotation.set(0, 0, -s * life.hipsZ);
    h.getNormalizedBoneNode("rightUpperLeg")?.rotation.set(0, 0, -s * life.hipsZ);
    const chest = h.getNormalizedBoneNode("chest");
    if (chest) chest.rotation.x = s * bones.chestX;
    const spine = h.getNormalizedBoneNode("spine");
    // 背骨は腰の傾きを 6 割ほど戻して、上半身をまっすぐに近づける(片足立ちの釣り合い)
    if (spine)
      spine.rotation.set(
        s * (bones.spine.x + life.torso.spineX),
        0,
        s * (bones.spine.z - life.hipsZ * 0.6),
      );
    // 肩: 息を吸うと少し上がる。左肩は z が + で上がり、右肩は逆
    h.getNormalizedBoneNode("leftShoulder")?.rotation.set(0, 0, s * bones.shoulderLift);
    h.getNormalizedBoneNode("rightShoulder")?.rotation.set(0, 0, -s * bones.shoulderLift);
    const head = h.getNormalizedBoneNode("head");
    if (head)
      head.rotation.set(
        s * (bones.head.x + life.torso.headX),
        bones.head.y,
        s * (bones.head.z + life.torso.headZ - life.hipsZ * 0.3),
      );
    // 腕と指は体の回転を当てた後に合わせる(胸が傾いても組んだ手が体に付いていく)
    this.arms?.update(this.state, this.idlePose, dt, life);
    // ときどきの仕草が始まったとき、同じ名前のファイルがあればそちらを重ねる
    if (life.playing && life.playing !== this.lastLifeAction)
      this.clips?.play(life.playing as ClipName, t);
    this.lastLifeAction = life.playing;
    // モーションファイルを手続きの動きの上に重ねる。待機ポーズのファイル(idle)は、手を組む状態で
    // 手続きの仕草をしていないときだけ出す(考え中の顎に手・困りの手などは手続きの姿勢を見せる)
    this.clips?.apply(t, dt, BASE_CLIP_STATES.has(this.state) && !life.playing);

    const look = this.gaze.update(this.state, t, dt, this.cursor, this.followCursor);
    // 見る先が大きく変わったら、一緒にまばたきする
    if (this.gaze.takeJump()) this.blinker.trigger(t);
    // 視線の先: カメラの位置から、見る方向へ少しずらした点
    const goal = this.camera.position.clone();
    goal.x += look.x * 0.45;
    goal.y += look.y * 0.35;
    this.lookTarget.position.lerp(goal, 1 - Math.exp(-10 * dt));

    vrm.update(dt);

    // 足元の影と声の輪を腰の真下へ(重心移動で腰が少し動く)。影の大きさは頭の高さから
    if (this.lights.shadowVisible || this.voiceRing.visible) {
      const hipsNode = h.getRawBoneNode("hips");
      const headNode = h.getRawBoneNode("head");
      if (hipsNode && headNode) {
        const hp = hipsNode.getWorldPosition(this.tmpVec);
        const hx = hp.x;
        const hz = hp.z;
        this.voiceRing.place(hx, hz);
        if (this.lights.shadowVisible)
          this.lights.placeShadow(hx, hz, headNode.getWorldPosition(this.tmpVec).y);
      }
    }
    // 声の輪: 話している間は口の開き、聞いている間はマイクの音量で棒を伸ばす
    if (this.voiceRing.visible) {
      const level =
        this.state === "listening" ? this.micLevel : levelFromMouth(this.mouth.weights(t));
      this.voiceRing.update(this.state, t, dt, level);
    }
  }

  /** 毎フレームの計算で使い回すベクトル(ゴミを増やさないため) */
  private readonly tmpVec = new THREE.Vector3();

  /**
   * プリセット名の表情がモデルに無いとき、同名の独自表情(先頭大文字など)で代用する。
   * 例: VRM 0.x には「おどろき」のプリセットが無く、モデル作者が "Surprised" を独自に足していることがある。
   */
  private resolveExpression(vrm: VRM, preset: string): string | null {
    const em = vrm.expressionManager;
    if (!em) return null;
    if (em.getExpression(preset)) return preset;
    const alt = preset[0].toUpperCase() + preset.slice(1);
    return em.getExpression(alt) ? alt : null;
  }
}
