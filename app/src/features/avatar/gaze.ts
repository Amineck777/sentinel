// 視線(アバターの舞台 avatarStage.ts の部品。設計の健康診断 2026-11-30 の M3)。
// 状態・時刻・マウスの位置から「どこを見るか」を決め、首の向き(yaw・pitch)をそちらへ少し寄せる。
// three.js は使わない。目の向きを VRM に当てるのは舞台の仕事。

import type { AvatarState } from "./cueChannel";
import { approach } from "./smooth";

/** 見る先。キャンバス上の割合(-1〜1、外なら絶対値が 1 を超える。+x=右 +y=上) */
export type Look = { x: number; y: number };

/** よそ見・マウスを追うときの範囲 */
const CURSOR_LIMIT = 1.6;
/** 目の細かい動きの大きさ(見る先の割合)。大きくすると落ち着きなく見える */
const SACCADE = { x: 0.05, y: 0.035 } as const;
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
  /** 目の細かい動き(サッカード)。見ている点のまわりで、目だけが小さく跳ぶ(ADR 0121 PR2) */
  private readonly saccade: Look = { x: 0, y: 0 };
  private nextSaccadeAt = 0;
  /** update が返す「目が見る先」= 見る先 + 目の細かい動き */
  private readonly eyes: Look = { x: 0, y: 0 };
  /** 前のフレームの見る先と、見る先が大きく変わったか(舞台がまばたきのきっかけに使う) */
  private readonly prev: Look = { x: 0, y: 0 };
  private jumped = false;

  /**
   * random はテストで決まった並びに差し替えられるようにしている。
   * 目の細かい動きは別の乱数(saccadeRandom)にして、よそ見の並びのテストに影響しないようにする
   */
  constructor(
    private readonly random: () => number = Math.random,
    private readonly saccadeRandom: () => number = Math.random,
  ) {}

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

    // 見る先が大きく変わった(よそ見の始まり・考え込む・マウスが大きく動いた)
    if (Math.hypot(target.x - this.prev.x, target.y - this.prev.y) > 0.5) this.jumped = true;
    this.prev.x = target.x;
    this.prev.y = target.y;

    // 目の細かい動き: 0.5〜2 秒ごとに、見ている点のまわりの少しずれた所へ目が跳ぶ。
    // 人は一点を見ていても目が止まっていないので、これが無いと「見つめる人形」に見える。
    // 居眠り中は目を閉じているので動かさない
    if (t >= this.nextSaccadeAt) {
      const still = state === "sleeping";
      this.saccade.x = still ? 0 : (this.saccadeRandom() * 2 - 1) * SACCADE.x;
      this.saccade.y = still ? 0 : (this.saccadeRandom() * 2 - 1) * SACCADE.y;
      this.nextSaccadeAt = t + 0.5 + this.saccadeRandom() * 1.5;
    }
    this.eyes.x = target.x + this.saccade.x;
    this.eyes.y = target.y + this.saccade.y;
    return this.eyes;
  }

  /** 前に呼んでから、見る先が大きく変わったか(読むと false に戻る) */
  takeJump(): boolean {
    const j = this.jumped;
    this.jumped = false;
    return j;
  }
}

function set(look: Look, x: number, y: number): void {
  look.x = x;
  look.y = y;
}
