// モーションファイル(VRMA・Mixamo の FBX)を読み、手続きの動きの上に重ねて再生する(ADR 0121 の PR5)。
//
// 読み方:
//   - VRMA: @pixiv/three-vrm-animation で読み、VRM の骨にそのまま当てる(骨の名前と向きの合わせ込みが要らない)
//   - FBX(Mixamo): three.js の FBXLoader で読み、Mixamo の骨名 → VRM の骨名の対応表と、
//     基準姿勢の違いの補正で変換する(three-vrm の公式例 loadMixamoAnimation と同じやり方)
//   どちらも「骨の回転」だけを使う。腰の位置(窓の中で体が動いてしまう)・表情・視線のトラックは捨てる。
//   表情と視線は、今までどおり face.ts と gaze.ts が決める
//
// 重ね方(ClipPlayer):
//   手続きの動き(呼吸・視線・組んだ手)を先に骨へ当て、その値を覚えてからクリップを当て、
//   2 つを重み(入り 0.3 秒・抜け 0.4 秒)で混ぜる。AnimationMixer 自身の重みを使わないのは、
//   重みが 1 未満のときに「読み込み時の姿勢」と混ぜてしまい、手続きの動きと混ざらないため。
//   頭と胸は重みを少し下げ(CLIP_KEEP)、クリップの間も視線と呼吸が少し残るようにする

import * as THREE from "three";
import { FBXLoader } from "three/examples/jsm/loaders/FBXLoader.js";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import type { VRM, VRMHumanBoneName } from "@pixiv/three-vrm";
import {
  createVRMAnimationHumanoidTracks,
  VRMAnimationLoaderPlugin,
  type VRMAnimation,
} from "@pixiv/three-vrm-animation";
import type { ClipName } from "./clipMap";

/** 入り・抜けの秒数(設計書: 0.3 秒で入り、0.4 秒で戻る) */
export const CLIP_FADE_IN = 0.3;
export const CLIP_FADE_OUT = 0.4;
/** 待機ポーズのクリップ(idle)を出したり引っ込めたりする速さ(1 秒あたり。大きいほど速い) */
const BASE_RATE = 6;
/**
 * クリップをどのくらい強く当てるか(骨ごと。書いていない骨は 1 = クリップのとおり)。
 * 頭と胸は少し弱めて、クリップの間も視線(頭の向き)と呼吸が残るようにする
 */
export const CLIP_KEEP: Partial<Record<VRMHumanBoneName, number>> = {
  head: 0.7,
  neck: 0.7,
  chest: 0.85,
  upperChest: 0.85,
};

/** Mixamo の骨名(FBX の中の名前)→ VRM の骨名。three-vrm の公式例と同じ対応 */
const MIXAMO_TO_VRM: Record<string, VRMHumanBoneName> = {
  mixamorigHips: "hips",
  mixamorigSpine: "spine",
  mixamorigSpine1: "chest",
  mixamorigSpine2: "upperChest",
  mixamorigNeck: "neck",
  mixamorigHead: "head",
  ...side("Left", "left"),
  ...side("Right", "right"),
};

function side(m: "Left" | "Right", v: "left" | "right"): Record<string, VRMHumanBoneName> {
  const pairs: [string, string][] = [
    ["Shoulder", "Shoulder"],
    ["Arm", "UpperArm"],
    ["ForeArm", "LowerArm"],
    ["Hand", "Hand"],
    ["HandThumb1", "ThumbMetacarpal"],
    ["HandThumb2", "ThumbProximal"],
    ["HandThumb3", "ThumbDistal"],
    ["UpLeg", "UpperLeg"],
    ["Leg", "LowerLeg"],
    ["Foot", "Foot"],
    ["ToeBase", "Toes"],
  ];
  for (const [mx, vr] of [
    ["Index", "Index"],
    ["Middle", "Middle"],
    ["Ring", "Ring"],
    ["Pinky", "Little"],
  ]) {
    pairs.push([`Hand${mx}1`, `${vr}Proximal`], [`Hand${mx}2`, `${vr}Intermediate`]);
    pairs.push([`Hand${mx}3`, `${vr}Distal`]);
  }
  return Object.fromEntries(
    pairs.map(([mx, vr]) => [`mixamorig${m}${mx}`, `${v}${vr}` as VRMHumanBoneName]),
  );
}

/** ファイルの中身から、この VRM 用のクリップ(骨の回転だけ)を作る */
export async function loadClip(
  data: ArrayBuffer,
  fileName: string,
  vrm: VRM,
): Promise<THREE.AnimationClip> {
  const clip = /\.fbx$/i.test(fileName) ? mixamoClip(data, vrm) : await vrmaClip(data, vrm);
  if (clip.tracks.length === 0) throw new Error("このモデルに当てられる骨の動きがありません");
  clip.name = fileName;
  return clip;
}

async function vrmaClip(data: ArrayBuffer, vrm: VRM): Promise<THREE.AnimationClip> {
  const loader = new GLTFLoader();
  loader.register((parser) => new VRMAnimationLoaderPlugin(parser));
  const gltf = await loader.parseAsync(data, "");
  const anim = (gltf.userData.vrmAnimations as VRMAnimation[] | undefined)?.[0];
  if (!anim) throw new Error("VRMA ではありません(VRMC_vrm_animation が無い)");
  // 回転だけを使う(腰の位置・表情・視線は使わない。上の説明)
  const { rotation } = createVRMAnimationHumanoidTracks(anim, vrm.humanoid, vrm.meta.metaVersion);
  return new THREE.AnimationClip("vrma", anim.duration, [...rotation.values()]);
}

function mixamoClip(data: ArrayBuffer, vrm: VRM): THREE.AnimationClip {
  const asset = new FBXLoader().parse(data, "");
  const source =
    THREE.AnimationClip.findByName(asset.animations, "mixamo.com") ?? asset.animations[0];
  if (!source) throw new Error("FBX に動きが入っていません");
  const restInverse = new THREE.Quaternion();
  const parentRest = new THREE.Quaternion();
  const q = new THREE.Quaternion();
  const tracks: THREE.KeyframeTrack[] = [];
  // VRM 0.x は読み込み時に体ごと 180 度回している(rotateVRM0)ので、x・z の成分の向きを逆にする
  const flip = vrm.meta.metaVersion === "0";
  for (const track of source.tracks) {
    const [rigName, property] = track.name.split(".");
    if (property !== "quaternion") continue; // 回転だけ使う
    const bone = MIXAMO_TO_VRM[rigName];
    const node = bone ? vrm.humanoid.getNormalizedBoneNode(bone) : null;
    const rig = asset.getObjectByName(rigName);
    if (!node || !rig?.parent) continue;
    // Mixamo の骨は基準姿勢(T ポーズ)でも回っているので、「基準姿勢からの回転」に直す:
    //   VRM の回転 = 親の基準の向き × Mixamo の回転 × 自分の基準の向きの逆
    rig.getWorldQuaternion(restInverse).invert();
    rig.parent.getWorldQuaternion(parentRest);
    const values = new Float32Array(track.values.length);
    for (let i = 0; i < values.length; i += 4) {
      q.fromArray(track.values, i).premultiply(parentRest).multiply(restInverse);
      q.toArray(values, i);
      if (flip) {
        values[i] = -values[i];
        values[i + 2] = -values[i + 2];
      }
    }
    tracks.push(new THREE.QuaternionKeyframeTrack(`${node.name}.quaternion`, track.times, values));
  }
  return new THREE.AnimationClip("mixamo", source.duration, tracks);
}

/** 再生中のクリップ 1 本。骨ごとに「どのくらい強く当てるか」を持つ */
type Playing = {
  name: ClipName;
  mixer: THREE.AnimationMixer;
  nodes: { node: THREE.Object3D; keep: number }[];
  startedAt: number;
  /** 1 回だけの仕草が終わる時刻。待機ポーズ(繰り返し)は Infinity */
  endAt: number;
  weight: number;
};

/**
 * クリップを持ち、手続きの動きの上に重ねて当てる係。モデルを読み直したら作り直す。
 *
 * 1 フレームの使い方(avatarStage.ts の animate):
 *   begin(t) → 手続きの動き(体幹・腕)を骨に当てる → apply(t, dt, base)
 */
export class ClipPlayer {
  private readonly clips = new Map<ClipName, THREE.AnimationClip>();
  /** 待機ポーズのクリップ(idle)。読み込んだら常に回し、状態に合わせて出し入れする */
  private base: Playing | null = null;
  /** 1 回だけの仕草(お辞儀など) */
  private top: Playing | null = null;
  /** どれかのクリップが動かす骨。毎フレームの初めに、基準の向き(回転なし)へ戻す */
  private readonly touched = new Set<THREE.Object3D>();
  private readonly snapshot = new THREE.Quaternion();

  constructor(private readonly vrm: VRM) {}

  /** 読み込んだクリップを登録する(同じ名前は置き換え) */
  set(name: ClipName, clip: THREE.AnimationClip): void {
    this.clips.set(name, clip);
    for (const { node } of this.nodesOf(clip)) this.touched.add(node);
    if (name === "idle") this.base = this.start("idle", 0, Infinity);
  }

  has(name: string): boolean {
    return this.clips.has(name as ClipName);
  }

  get names(): ClipName[] {
    return [...this.clips.keys()];
  }

  /** 1 回だけの仕草を再生する。再生中の仕草は差し替える。無ければ false */
  play(name: ClipName, t: number): boolean {
    const clip = this.clips.get(name);
    if (!clip || name === "idle") return false;
    this.stop(this.top);
    this.top = this.start(name, t, t + clip.duration);
    return true;
  }

  /** 1 回だけの仕草を再生中か(その間は手続きの仕草を始めない) */
  get playing(): ClipName | null {
    return this.top?.name ?? null;
  }

  /**
   * フレームの初め(手続きの動きを当てる前)に呼ぶ。終わった仕草を片付け、クリップが動かした骨を
   * 回転なしに戻す。脚など手続きの動きが触らない骨が、クリップの最後の姿勢のまま残らないように。
   * 片付け(AnimationMixer の停止)は骨を読み込み時の向きに戻すので、手続きの動きを当てる前にする
   */
  begin(t: number): void {
    if (this.top && t >= this.top.endAt) {
      this.stop(this.top);
      this.top = null;
    }
    for (const node of this.touched) node.quaternion.identity();
  }

  /**
   * 手続きの動きを当てた後に呼ぶ。baseOn は待機ポーズのクリップを出すか
   * (考え中・困り・居眠りは手続きの姿勢のほうが合うので、呼ぶ側が false にする)
   */
  apply(t: number, dt: number, baseOn: boolean): void {
    if (this.base) {
      // 出し入れは滑らかに(状態が変わるたびに手がパッと移らないように)
      // 1 回だけの仕草の間も回しておき、仕草はこの姿勢から入って、この姿勢へ戻る
      const goal = baseOn ? 1 : 0;
      this.base.weight += (goal - this.base.weight) * (1 - Math.exp(-BASE_RATE * dt));
      this.blend(this.base, dt, this.base.weight);
    }
    if (this.top) this.blend(this.top, dt, oneShotWeight(this.top, t));
  }

  dispose(): void {
    this.stop(this.base);
    this.stop(this.top);
    this.base = this.top = null;
  }

  private start(name: ClipName, t: number, endAt: number): Playing {
    const clip = this.clips.get(name)!;
    const mixer = new THREE.AnimationMixer(this.vrm.scene);
    const action = mixer.clipAction(clip);
    if (endAt !== Infinity) {
      action.setLoop(THREE.LoopOnce, 1);
      action.clampWhenFinished = true;
    }
    action.play();
    return { name, mixer, nodes: this.nodesOf(clip), startedAt: t, endAt, weight: 0 };
  }

  private stop(p: Playing | null): void {
    if (!p) return;
    p.mixer.stopAllAction();
    p.mixer.uncacheRoot(this.vrm.scene);
  }

  /** 今の骨の向き(手続きの動き)と、クリップの向きを weight で混ぜる */
  private blend(p: Playing, dt: number, weight: number): void {
    // 重みが 0 でも時間は進める(引っ込めている間も待機ポーズは回り続ける)。
    // mixer は骨へ直接書くので、手続きの動きを覚えておいて混ぜ戻す
    const before = p.nodes.map(({ node }) => node.quaternion.clone());
    p.mixer.update(dt);
    p.nodes.forEach(({ node, keep }, i) => {
      this.snapshot.copy(node.quaternion);
      node.quaternion.slerpQuaternions(before[i], this.snapshot, weight * keep);
    });
  }

  private nodesOf(clip: THREE.AnimationClip): { node: THREE.Object3D; keep: number }[] {
    const keepOf = new Map<string, number>();
    for (const [bone, keep] of Object.entries(CLIP_KEEP)) {
      const node = this.vrm.humanoid.getNormalizedBoneNode(bone as VRMHumanBoneName);
      if (node && keep !== undefined) keepOf.set(node.name, keep);
    }
    const out: { node: THREE.Object3D; keep: number }[] = [];
    for (const track of clip.tracks) {
      const name = track.name.split(".")[0];
      const node = this.vrm.scene.getObjectByName(name);
      if (node) out.push({ node, keep: keepOf.get(name) ?? 1 });
    }
    return out;
  }
}

/** 1 回だけの仕草の重み: 0.3 秒で入り、終わりの 0.4 秒で抜ける(短いクリップは割合で縮める) */
export function oneShotWeight(p: { startedAt: number; endAt: number }, t: number): number {
  const length = p.endAt - p.startedAt;
  const scale = Math.min(1, length / (CLIP_FADE_IN + CLIP_FADE_OUT));
  const fadeIn = (t - p.startedAt) / (CLIP_FADE_IN * scale || 1);
  const fadeOut = (p.endAt - t) / (CLIP_FADE_OUT * scale || 1);
  return Math.max(0, Math.min(1, fadeIn, fadeOut));
}
