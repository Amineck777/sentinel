/**
 * 触れたときの「その場の見た目の反応」の表(アバターに触れる機能。設計 v0.1「反応」)。
 *
 * 部位 × 押し方 → 表情・強さ・小さな動き。コアに聞かなくても(コアが止まっていても)すぐ出せる反応で、
 * セリフはコア(Pack の touch.yaml。PR2)が決める。
 * 部位ごとの反応を直したいときはこの表を書き換える(手順は MAINTENANCE.md「アバターに触れる」)。
 */
import type { Emotion } from "./face";
import type { TouchMotion } from "./pose";
import type { TouchPart } from "./touchParts";

/** 押し方(touchGesture.ts の結果を、反応の表で使う名前にしたもの) */
export type TouchGesture = "tap" | "stroke" | "hold";

export type TouchReaction = {
  /** 表情(VRM のプリセット名) */
  face: Emotion;
  /** 表情の強さ 0〜1(設定の「表情の強さ」をさらに掛ける) */
  weight: number;
  /** 小さな動き(pose.ts) */
  motion: TouchMotion | null;
  /** この表情を見せる時間(ミリ秒)。過ぎたら待機中の顔へ戻る */
  holdMs: number;
};

/** タッチ(つつく)の反応。部位ごと */
const TAP: Record<TouchPart, TouchReaction> = {
  // 頭: 「はい、お呼びでしょうか」と小さくうなずく
  head: { face: "happy", weight: 0.5, motion: "nod", holdMs: 2500 },
  // 髪: 気づいて振り向く
  hair: { face: "happy", weight: 0.35, motion: "turn", holdMs: 2500 },
  // 顔・頬: 照れて視線をそらす
  face: { face: "relaxed", weight: 0.6, motion: "shy", holdMs: 3000 },
  // 肩・腕: 「どうかなさいましたか?」と振り向く
  shoulder: { face: "surprised", weight: 0.3, motion: "turn", holdMs: 2000 },
  arm: { face: "surprised", weight: 0.3, motion: "turn", holdMs: 2000 },
  // 手: うれしそうにうなずく
  hand: { face: "happy", weight: 0.6, motion: "nod", holdMs: 3000 },
  // 胸・お腹・腰・脚: 驚いて肩をすくめ、照れる(断らない。2026-12-01 悠斗が決定)
  chest: { face: "surprised", weight: 0.7, motion: "flinch", holdMs: 3000 },
  belly: { face: "surprised", weight: 0.6, motion: "flinch", holdMs: 2500 },
  hip: { face: "surprised", weight: 0.7, motion: "flinch", holdMs: 3000 },
  leg: { face: "surprised", weight: 0.5, motion: "flinch", holdMs: 2500 },
  // どこか分からない: 気づいて振り向くだけ
  body: { face: "surprised", weight: 0.3, motion: "turn", holdMs: 2000 },
};

/** 撫でている最中の顔(目を細めて、頭を手のほうへ少し傾ける。傾きは pose.ts の撫での姿勢) */
const STROKING: TouchReaction = { face: "relaxed", weight: 0.8, motion: null, holdMs: 1500 };
/** 撫で終わったあとの顔 */
const STROKE_END: TouchReaction = { face: "happy", weight: 0.5, motion: "nod", holdMs: 3000 };

/**
 * 部位 × 押し方 → 反応。null なら何もしない。
 * 撫では頭・髪でしか起きない(touchGesture.ts が頭・髪で押したときだけ撫でを見分ける)。
 * 長押しは、頭・髪なら撫でと同じ、それ以外は何もしない(手を置いているだけ)
 */
export function reactionOf(
  part: TouchPart,
  gesture: TouchGesture | "stroking",
): TouchReaction | null {
  if (gesture === "stroking") return STROKING;
  if (gesture === "stroke") return STROKE_END;
  if (gesture === "hold") return part === "head" || part === "hair" ? STROKE_END : null;
  return TAP[part];
}
