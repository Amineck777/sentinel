// 体の姿勢(アバターの舞台 avatarStage.ts の部品。設計の健康診断 2026-11-30 の M3)。
// 呼吸・体の揺れ・状態ごとの頭の傾き・うなずきを、時刻から骨の角度(ラジアン)にする。
// three.js は使わない。骨に当てるのは舞台の仕事。

import type { AvatarState } from "./cueChannel";
import { approach } from "./smooth";

/** 状態ごとの頭・背骨の傾き(ラジアン)。x=うなずく向き(+で下を向く) z=首をかしげる */
export const POSE: Record<AvatarState, { headX: number; headZ: number; spineX: number }> = {
  idle: { headX: 0, headZ: 0, spineX: 0 },
  listening: { headX: 0.04, headZ: 0.03, spineX: 0.04 },
  thinking: { headX: -0.08, headZ: 0.13, spineX: 0 },
  speaking: { headX: 0, headZ: 0, spineX: 0.02 },
  sleeping: { headX: 0.32, headZ: 0.1, spineX: 0.06 },
  // うとうと: 少しうつむいて首をかしげる / 高揚: 少し顔を上げて背筋を伸ばす
  drowsy: { headX: 0.16, headZ: 0.07, spineX: 0.04 },
  excited: { headX: -0.05, headZ: 0, spineX: -0.015 },
  error: { headX: 0.14, headZ: -0.04, spineX: 0.03 },
};

/**
 * 触れたときの小さな動き(アバターに触れる機能。touchReactions.ts の表から選ばれる)。
 * - nod: 小さくうなずく
 * - turn: 気づいて少し振り向く(首を横へ向けて戻す)
 * - shy: 照れて、うつむき気味に顔をそらす
 * - flinch: 驚いて身を引き、肩をすくめる(背中と頭を一瞬うしろへ)
 */
export type TouchMotion = "nod" | "turn" | "shy" | "flinch";

/** 動きごとの長さ(秒) */
const MOTION_SEC: Record<Exclude<TouchMotion, "nod">, number> = {
  turn: 0.9,
  shy: 1.8,
  flinch: 0.7,
};

/** 撫でられている間の頭の傾き(ラジアン)。少しうつむき、手のほうへ首をかしげる */
const PETTING = { headX: 0.07, headZ: 0.09 };

/**
 * 動きの時刻 q(0→1)での骨の角度のずれ。山なり(sin)で始まりと終わりは 0。
 * three.js を使わない純粋な計算にして、テストできるようにしてある
 */
export function motionOffset(
  motion: Exclude<TouchMotion, "nod">,
  q: number,
): { headX: number; headY: number; headZ: number; spineX: number } {
  const zero = { headX: 0, headY: 0, headZ: 0, spineX: 0 };
  if (q <= 0 || q >= 1) return zero;
  const bump = Math.sin(Math.PI * q);
  switch (motion) {
    case "turn":
      return { ...zero, headY: 0.14 * bump };
    case "shy":
      // 入りは速く、戻りはゆっくり(0.3 で一番そらし、そこから戻る)
      return {
        ...zero,
        headX: 0.1 * shyCurve(q),
        headY: -0.22 * shyCurve(q),
        headZ: 0.06 * shyCurve(q),
      };
    case "flinch":
      return { ...zero, headX: -0.08 * bump, spineX: -0.07 * bump };
  }
}

/** 照れの動きの形: 0.3 までに 1 へ上がり、そこから 0 へゆっくり戻る */
function shyCurve(q: number): number {
  return q < 0.3
    ? Math.sin((Math.PI / 2) * (q / 0.3))
    : Math.cos((Math.PI / 2) * ((q - 0.3) / 0.7));
}

/** 骨ごとの角度。舞台がそのまま VRM の骨に当てる */
export type BoneAngles = {
  chestX: number;
  /** 肩の上がり具合(ラジアン)。息を吸うと少し上がる。左右の向きは舞台が付ける(ADR 0121 PR2) */
  shoulderLift: number;
  spine: { x: number; z: number };
  head: { x: number; y: number; z: number };
};

export class Posture {
  /** 今の傾き。状態が変わると POSE の値へ滑らかに移る */
  readonly tilt = { headX: 0, headZ: 0, spineX: 0 };
  private nodStartedAt = -1;
  private nextListenNodAt = 0;
  /** 触れたときの動き(1つだけ。新しい動きが来たら置き換える) */
  private motion: { kind: Exclude<TouchMotion, "nod">; startedAt: number } | null = null;
  /** 撫でられているか。傾きは急に変えず、petAmount を 0↔1 で滑らかに動かす */
  petting = false;
  private petAmount = 0;

  constructor(private readonly random: () => number = Math.random) {}

  /** 状態が変わった(時刻 t)。聞き始めは 1.5 秒後に最初のうなずき */
  enter(state: AvatarState, t: number): void {
    if (state === "listening") this.nextListenNodAt = t + 1.5;
  }

  /** 触れたときの動き・撫でられている最中か(待機中のときどきの仕草を始めないため) */
  get busy(): boolean {
    return this.petting || this.motion !== null;
  }

  /** 小さくうなずく(送信した瞬間・文の切れ目) */
  nod(t: number): void {
    this.nodStartedAt = t;
  }

  /** 触れたときの小さな動きを始める(時刻 t) */
  play(motion: TouchMotion, t: number): void {
    if (motion === "nod") this.nod(t);
    else this.motion = { kind: motion, startedAt: t };
  }

  /** 時刻 t の骨の角度。yaw・pitch は視線(gaze.ts)が決めた頭の向き */
  update(state: AvatarState, t: number, dt: number, yaw: number, pitch: number): BoneAngles {
    const goal = POSE[state];
    const p = this.tilt;
    p.headX = approach(p.headX, goal.headX, 3, dt);
    p.headZ = approach(p.headZ, goal.headZ, 3, dt);
    p.spineX = approach(p.spineX, goal.spineX, 3, dt);

    // 聞いている間はときどき小さくうなずく
    if (state === "listening" && t >= this.nextListenNodAt) {
      this.nod(t);
      this.nextListenNodAt = t + 3 + this.random() * 3;
    }
    let nod = 0;
    if (this.nodStartedAt >= 0) {
      const q = (t - this.nodStartedAt) / 0.5;
      if (q >= 1) this.nodStartedAt = -1;
      else nod = 0.11 * Math.sin(Math.PI * q);
    }

    // 触れたときの動きと、撫でられている間の傾き
    let m = { headX: 0, headY: 0, headZ: 0, spineX: 0 };
    if (this.motion) {
      const q = (t - this.motion.startedAt) / MOTION_SEC[this.motion.kind];
      if (q >= 1) this.motion = null;
      else m = motionOffset(this.motion.kind, q);
    }
    this.petAmount = approach(this.petAmount, this.petting ? 1 : 0, 2.5, dt);

    // 呼吸(居眠り・うとうと中はゆっくり深く、高揚は少し速く)と、呼吸とずらした周期の体の揺れ
    const slow = state === "sleeping" || state === "drowsy";
    const rate = slow ? 0.9 : state === "excited" ? 2.2 : 1.6;
    const breath = Math.sin(t * rate) * (slow ? 0.025 : 0.015);
    const sway = Math.sin(t * 0.83) * 0.018 + Math.sin(t * 0.37) * 0.008;

    return {
      chestX: breath,
      // 肩は呼吸と同じ周期で、ごく小さく上下させる(吸うと上がる)
      shoulderLift: breath * 0.8,
      spine: { x: p.spineX + m.spineX, z: sway },
      // 頭は目より少し遅れて、少しだけ視線の方へ向く(追いすぎない)
      head: {
        x: p.headX + nod + pitch + m.headX + PETTING.headX * this.petAmount,
        y: yaw + m.headY,
        z: p.headZ - sway * 0.5 + m.headZ + PETTING.headZ * this.petAmount,
      },
    };
  }
}
