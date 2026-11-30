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

/** 骨ごとの角度。舞台がそのまま VRM の骨に当てる */
export type BoneAngles = {
  chestX: number;
  spine: { x: number; z: number };
  head: { x: number; y: number; z: number };
};

export class Posture {
  /** 今の傾き。状態が変わると POSE の値へ滑らかに移る */
  readonly tilt = { headX: 0, headZ: 0, spineX: 0 };
  private nodStartedAt = -1;
  private nextListenNodAt = 0;

  constructor(private readonly random: () => number = Math.random) {}

  /** 状態が変わった(時刻 t)。聞き始めは 1.5 秒後に最初のうなずき */
  enter(state: AvatarState, t: number): void {
    if (state === "listening") this.nextListenNodAt = t + 1.5;
  }

  /** 小さくうなずく(送信した瞬間・文の切れ目) */
  nod(t: number): void {
    this.nodStartedAt = t;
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

    // 呼吸(居眠り・うとうと中はゆっくり深く、高揚は少し速く)と、呼吸とずらした周期の体の揺れ
    const slow = state === "sleeping" || state === "drowsy";
    const rate = slow ? 0.9 : state === "excited" ? 2.2 : 1.6;
    const breath = Math.sin(t * rate) * (slow ? 0.025 : 0.015);
    const sway = Math.sin(t * 0.83) * 0.018 + Math.sin(t * 0.37) * 0.008;

    return {
      chestX: breath,
      spine: { x: p.spineX, z: sway },
      // 頭は目より少し遅れて、少しだけ視線の方へ向く(追いすぎない)
      head: { x: p.headX + nod + pitch, y: yaw, z: p.headZ - sway * 0.5 },
    };
  }
}
