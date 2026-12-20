/**
 * チャット窓左上の「声のアイコン」の計算(ADR 0128)。描画は VoiceCore.tsx、ここは数だけ。
 * (ファイル名を voiceCore.ts にしないのは、Windows は大文字小文字を区別せず VoiceCore.tsx とぶつかるため)
 *
 * 中心の点のまわりに BARS 本の短い棒を放射状に並べ、声の大きさで棒を伸ばす。
 * 棒ごとに少しずつずらした波(sin)を掛けるので、輪が「うねる」ように見える。
 * 計算を React の外に出しておくと、テストで確かめられ、毎フレームの描き直しも安い。
 */
import type { CueState } from "../avatar/cueChannel";
import type { HudMotion } from "../../theme/theme";

/** 棒の本数。多いほど細かく波打つが、1 フレームで書き換える属性も増える */
export const BARS = 24;
/** 棒の根元の半径・最短・最長(SVG の座標。アイコン全体は 40×40) */
export const INNER_R = 9;
export const MIN_LEN = 1.5;
export const MAX_LEN = 8;

/** 動きの量ごとの、書き換えの間隔(ミリ秒)。「ふつう」約 30 回/秒、「少なめ」約 15 回/秒 */
export const FRAME_MS: Record<HudMotion, number> = { normal: 33, low: 66, off: Infinity };

/** この状態のときに、声の大きさで波打たせるか(話している・聞いている間だけ) */
export function wavesIn(state: CueState): boolean {
  return state === "speaking" || state === "listening";
}

/**
 * 声の大きさをなめらかにする。上がるときは速く、下がるときはゆっくり
 * (声の切れ目ごとに棒がパタパタ縮むと落ち着かないため)
 */
export function smoothLevel(prev: number, target: number): number {
  const k = target > prev ? 0.5 : 0.18;
  const next = prev + (target - prev) * k;
  return next < 0.005 ? 0 : next;
}

/**
 * i 本目の棒の長さ。t は秒。level 0 なら全部 MIN_LEN。
 * 0.55〜1.0 の波を掛けて、同じ大きさでも棒ごとに長さが違うようにする
 */
export function barLength(i: number, t: number, level: number): number {
  const wave = 0.55 + 0.45 * Math.sin(t * 7 + i * 0.8);
  const len = MIN_LEN + (MAX_LEN - MIN_LEN) * Math.min(1, Math.max(0, level)) * wave;
  return Math.round(len * 100) / 100;
}

/** i 本目の棒の向き(ラジアン。真上から時計回り) */
export function barAngle(i: number): number {
  return (i / BARS) * Math.PI * 2;
}

/** 棒の先端の座標(中心 20,20)。根元は INNER_R の円の上 */
export function barEnd(i: number, len: number): { x: number; y: number } {
  const a = barAngle(i);
  const r = INNER_R + len;
  return { x: 20 + r * Math.sin(a), y: 20 - r * Math.cos(a) };
}
