// 表情(アバターの舞台 avatarStage.ts の部品。設計の健康診断 2026-11-30 の M3)。
// 感情・まばたき・口・居眠りのあくびを合わせて、表情ごとの「目標の重み」を決める。
// 実際の重みを目標へ滑らかに寄せて VRM に当てるのは舞台の仕事(速さは expressionSpeed)。

import type { AvatarState } from "./cueChannel";
import { VOWELS, type Vowel } from "./lipsync";

/** 感情の表情。VRM 1.0 のプリセット名(VRM 0.x のモデルも three-vrm がこの名前に読み替える) */
export const EMOTIONS = ["neutral", "happy", "angry", "sad", "relaxed", "surprised"] as const;
export type Emotion = (typeof EMOTIONS)[number];

/** 居眠りの入りのあくびの長さ(秒) */
const YAWN_SEC = 2.4;

/** 居眠りの入り: 最初の 2.4 秒はあくび(0→1→0)。それ以外は 0 */
export function yawnOf(state: AvatarState, sinceState: number): number {
  return state === "sleeping" && sinceState < YAWN_SEC
    ? Math.sin((Math.PI * sinceState) / YAWN_SEC)
    : 0;
}

export type FaceInput = {
  state: AvatarState;
  emotion: Emotion;
  emotionWeight: number;
  /** 舞台の時刻(秒) */
  t: number;
  /** 今の状態になってからの秒数 */
  sinceState: number;
  /** まばたきの閉じ具合。居眠り中は呼ばない(まばたきの予定を進めないため) */
  blink: () => number;
  /** 母音ごとの口の開き。まばたきのあとに呼ぶ */
  mouth: () => Record<Vowel, number>;
};

/** 表情のプリセット名 → 目標の重み。感情 → まばたき → 母音の順に入る */
export function faceTargets(f: FaceInput): Map<string, number> {
  const targets = new Map<string, number>();
  const sleeping = f.state === "sleeping";
  const yawn = yawnOf(f.state, f.sinceState);
  // 1) 感情(困りのときは控えめに悲しげ)
  const emotion = f.state === "error" ? "sad" : f.emotion;
  const weight = f.state === "error" ? 0.35 : f.emotionWeight;
  for (const e of EMOTIONS) {
    if (e !== "neutral") targets.set(e, e === emotion ? weight : 0);
  }
  // 2) 瞬き(居眠り中は閉じたまま。うとうと中は半分閉じて、ときどき重たげにさらに閉じる)
  const drowsyEyes = 0.45 + 0.15 * Math.max(0, Math.sin(f.t * 0.7));
  const eyes = sleeping
    ? f.sinceState < YAWN_SEC
      ? 0.55 * yawn
      : 1
    : f.state === "drowsy"
      ? Math.max(drowsyEyes, f.blink())
      : f.blink();
  targets.set("blink", eyes);
  // 3) 口
  const mouth = f.mouth();
  if (yawn > 0) mouth.aa = Math.max(mouth.aa, 0.7 * yawn);
  for (const v of VOWELS) targets.set(v, mouth[v]);
  return targets;
}

/** 目標へ寄せる速さ。口は速く、感情はゆっくり切り替える。居眠りの目はゆっくり閉じる */
export function expressionSpeed(preset: string, state: AvatarState): number {
  if (preset === "blink") return state === "sleeping" ? 3 : 60;
  return VOWELS.includes(preset as Vowel) ? 25 : 8;
}
