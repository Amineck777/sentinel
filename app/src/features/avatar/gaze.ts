// 視線(アバターの舞台 avatarStage.ts の部品。設計の健康診断 2026-11-30 の M3)。
// 状態・時刻・マウスの位置から「どこを見るか」を決め、首の向き(yaw・pitch)をそちらへ少し寄せる。
// three.js は使わない。目の向きを VRM に当てるのは舞台の仕事。

import type { AvatarState } from "./cueChannel";
import { approach } from "./smooth";

/** 見る先。キャンバス上の割合(-1〜1、外なら絶対値が 1 を超える。+x=右 +y=上) */
export type Look = { x: number; y: number };

/** よそ見・マウスを追うときの範囲 */
const CURSOR_LIMIT = 1.6;
const clamp = (v: number) => Math.max(-CURSOR_LIMIT, Math.min(CURSOR_LIMIT, v));

export class Gaze {
  /** 見る先(最後に update で決めたもの) */
  readonly target: Look = { x: 0, y: 0 };
  /** 頭の向き。頭は目より少し遅れて、少しだけ視線の方へ向く */
  yaw = 0;
  pitch = 0;
  private glanceUntil = -1;
  private glanceDir = 1;
  private nextGlanceAt = 25;

  constructor(private readonly random: () => number = Math.random) {}

  /**
   * 時刻 t の見る先を決め、頭の向きを dt 秒ぶん寄せる。
   * マウスを追う・考え中は斜め上・ときどきよそ見。cursor が null なら正面
   */
  update(
    state: AvatarState,
    t: number,
    dt: number,
    cursor: Look | null,
    followCursor: boolean,
  ): Look {
    const target = this.target;
    if (state === "thinking") {
      set(target, -0.7, 0.8);
    } else if (state === "sleeping" || state === "error") {
      set(target, 0, -0.6);
    } else if (state === "drowsy") {
      set(target, 0, -0.3); // ぼんやり少し下を見る
    } else {
      // 待機中は 20〜60 秒に 1 回、2 秒ほどよそ見する(窓の外を見るような仕草)
      if (state === "idle" && t >= this.nextGlanceAt) {
        this.glanceUntil = t + 2;
        this.glanceDir = this.random() < 0.5 ? -1 : 1;
        this.nextGlanceAt = t + 20 + this.random() * 40;
      }
      if (t < this.glanceUntil) set(target, 0.9 * this.glanceDir, 0.1);
      else if (followCursor && cursor && state !== "listening")
        set(target, clamp(cursor.x), clamp(cursor.y));
      else set(target, 0, 0); // 聞いている間はこちら(カメラ)を見る
    }
    this.yaw = approach(this.yaw, target.x * 0.12, 2.5, dt);
    this.pitch = approach(this.pitch, -target.y * 0.07, 2.5, dt);
    return target;
  }
}

function set(look: Look, x: number, y: number): void {
  look.x = x;
  look.y = y;
}
