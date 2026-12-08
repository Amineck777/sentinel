/**
 * 描画の重さの歯止め(ADR 0122 PR1)。計算だけの部品。
 *
 * アバター窓は GPU(VRAM 8GB)を LLM と分け合うので、
 *   - 描く回数: 状態ごとの FPS と、歯車の「FPS の上限」の小さいほう
 *   - 描く細かさ: 画面の拡大率(高 DPI)をそのまま使わず、上限を付ける
 * の 2 つで重くなりすぎないようにする。
 */

/** 歯車で選べる FPS の上限。PC を買い替えたら 60 にする(MAINTENANCE.md) */
export const FPS_CAP_CHOICES = [24, 30, 45, 60] as const;
export const DEFAULT_FPS_CAP = 45;

/** 知らない値(手で書き換えた設定など)は、いちばん近い選択肢にする。数でなければ既定の 45 */
export function toFpsCap(value: number): number {
  if (!Number.isFinite(value)) return DEFAULT_FPS_CAP;
  let best: number = FPS_CAP_CHOICES[0];
  for (const c of FPS_CAP_CHOICES) if (Math.abs(c - value) < Math.abs(best - value)) best = c;
  return best;
}

/**
 * 実際に描く FPS。状態ごとの FPS(居眠り 10・うとうと 15 など、下げる仕組み)はそのまま使い、
 * 上限より速くはしない
 */
export function effectiveFps(stateFps: number, cap: number): number {
  return Math.min(stateFps, cap);
}

/**
 * 描く解像度の倍率の上限。4K 画面(拡大率 2〜3)で画素が 4〜9 倍になるのを防ぐ。
 * 1.5 あれば 1 画素の線がにじまない程度には細かい
 */
export const MAX_PIXEL_RATIO = 1.5;

export function renderPixelRatio(devicePixelRatio: number): number {
  const dpr = Number.isFinite(devicePixelRatio) && devicePixelRatio > 0 ? devicePixelRatio : 1;
  return Math.min(dpr, MAX_PIXEL_RATIO);
}

/**
 * クリック透過で「体の上」とみなす不透明度(0〜255)。
 * 足元の丸影(不透明度の最大 SHADOW_MAX_OPACITY)では当たらないよう、影より上にしてある
 */
export const HIT_ALPHA = 120;
/** 足元の丸影の中心の濃さ(0〜1)。HIT_ALPHA / 255 より小さくしておく */
export const SHADOW_MAX_OPACITY = 0.32;

/** 1 秒ごとに描いた回数を数える(試験パネルの「いまの FPS」) */
export class FpsMeter {
  private count = 0;
  private since = 0;
  fps = 0;

  /** 描いたら呼ぶ。now はミリ秒 */
  tick(now: number): void {
    if (this.since === 0) this.since = now;
    this.count++;
    const span = now - this.since;
    if (span >= 1000) {
      this.fps = (this.count * 1000) / span;
      this.count = 0;
      this.since = now;
    }
  }
}

/**
 * 1 フレームにかかった時間(ミリ秒)をならして持つ(試験パネルの「計算」「描く命令」)。
 * 計算 = 骨・表情・視線などの TypeScript の計算、描く命令 = three.js が GPU へ命令を出すまで。
 * GPU が実際に描く時間はここでは測れない(命令を出した後、GPU は別に動くため)
 */
export class FrameTimer {
  calcMs = 0;
  drawMs = 0;

  /** 1 フレームぶんを足す。急な 1 回に振り回されないよう、指数移動平均でならす */
  add(calcMs: number, drawMs: number): void {
    const k = 0.1;
    this.calcMs += (calcMs - this.calcMs) * k;
    this.drawMs += (drawMs - this.drawMs) * k;
  }
}
