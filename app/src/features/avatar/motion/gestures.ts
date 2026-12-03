// 会話の仕草(ADR 0121 の PR3。学習ノート 38)。
// お辞儀・うなずき・首かしげ・胸に手・口元に手・考える・手で示す・手を振る、の 8 種を
// 「手の目標と体幹の傾きを時刻ごとに差し替える」形(idleLife.ts の Step)で書く。
// どの文でどの仕草を出すかはコアが決め(PR4)、出すかどうか(量と間隔)はここの GestureGate が決める。
// three.js は使わない。

import type { HandGoal } from "./armPoses";
import type { Step } from "./idleLife";

/** 仕草の名前。コアの gesture.py(PR4)と同じ名前を使う */
export const GESTURE_NAMES = [
  "bow",
  "nod",
  "tilt",
  "hand_chest",
  "hand_mouth",
  "think",
  "present",
  "wave",
] as const;
export type GestureName = (typeof GESTURE_NAMES)[number];

/** 歯車の画面に出す名前(「仕草を試す」と試験パネル) */
export const GESTURE_LABEL: Record<GestureName, string> = {
  bow: "お辞儀",
  nod: "うなずき",
  tilt: "首をかしげる",
  hand_chest: "胸に手",
  hand_mouth: "口元に手",
  think: "考える",
  present: "手で示す",
  wave: "手を振る",
};

/** 仕草の出どころ: tag = モデルが書いたタグ / guess = 言葉からの推測 / test = 歯車・試験パネルから試す */
export type GestureSource = "tag" | "guess" | "test";

// ── 仕草の表(座標は armPoses.ts と同じ: [x=キャラの左, u=上, f=前]、長さは肩幅が単位) ──
// うなずき(nod)だけは、これまでの pose.ts のうなずきをそのまま使うので表に無い

/** お辞儀(浅い): 背中から 15 度ほど前へ倒し、頭も少し下げて、戻す。組んだ手は体に付いていく */
const BOW: Step[] = [
  { t: 0, torso: { spineX: 0.26, headX: 0.12 } },
  { t: 1.1, torso: {} },
  { t: 2.0 },
];

/** 首をかしげる(「〜でしょうか?」) */
const TILT: Step[] = [
  { t: 0, torso: { headZ: 0.14, headX: -0.03 } },
  { t: 1.3, torso: {} },
  { t: 2.0 },
];

/** 片手を胸に当てる(「お任せください」「安心しました」) */
const HAND_CHEST: Step[] = [
  {
    t: 0,
    right: {
      base: "chest",
      at: [0.02, 0.22, 0.55],
      along: [0.75, 0.45, 0],
      palm: [0, 0, -1],
      pole: [-1, -0.6, -0.3],
      shape: "together",
    },
    rate: 4,
    torso: { headX: 0.04 },
  },
  { t: 1.6, right: null, rate: 3, torso: {} },
  { t: 2.6 },
];

/** 口元に手を添える(「ふふ」「まあ」) */
const HAND_MOUTH: Step[] = [
  {
    t: 0,
    right: {
      base: "head",
      at: [-0.02, -0.33, 0.45],
      along: [0.4, 0.85, 0.1],
      palm: [0.3, 0, -1],
      pole: [-1, -1, 0],
      shape: "relaxed",
    },
    rate: 4.5,
    torso: { headX: 0.03, headZ: 0.04 },
  },
  { t: 1.3, right: null, rate: 3, torso: {} },
  { t: 2.3 },
];

/** 顎に手を当てて考える(「そうですね…」)。考え中の姿勢(armPoses.ts の THINKING)の右手と同じ形 */
const THINK: Step[] = [
  {
    t: 0,
    right: {
      base: "head",
      at: [-0.05, -0.5, 0.45],
      along: [0.15, 0.85, 0.35],
      palm: [0.6, 0, -0.8],
      pole: [-0.4, -1, 0],
      shape: "looseFist",
    },
    rate: 3.5,
    torso: { headZ: 0.08 },
  },
  { t: 1.8, right: null, rate: 3, torso: {} },
  { t: 2.8 },
];

/** 手のひらを上にして前を示す(「こちらです」「どうぞ」) */
const PRESENT: Step[] = [
  {
    t: 0,
    right: {
      base: "chest",
      at: [-0.65, -0.4, 0.85],
      along: [-0.45, 0, 0.9],
      palm: [0, 1, 0.1],
      pole: [-1, -1, -0.3],
      shape: "flat",
    },
    rate: 4,
    torso: { headZ: -0.04 },
  },
  { t: 1.5, right: null, rate: 3, torso: {} },
  { t: 2.5 },
];

/** 手を振る(「いってらっしゃいませ」): 右手を肩の前へ上げ、左右に 3 往復 */
const WAVE_UP = (dx: number, lean: number): HandGoal => ({
  base: "chest",
  at: [-0.55 + dx, 0.35, 0.45],
  along: [lean, 1, 0.1],
  palm: [0, 0, 1],
  pole: [-1, -1, -0.2],
  shape: "flat",
});
const WAVE: Step[] = [
  { t: 0, right: WAVE_UP(0, 0), rate: 5, torso: { headZ: -0.05 } },
  ...[0.55, 0.83, 1.11, 1.39, 1.67, 1.95].map((t, i): Step => ({
    t,
    right: i % 2 === 0 ? WAVE_UP(-0.07, -0.35) : WAVE_UP(0.07, 0.35),
    rate: 10,
    torso: { headZ: -0.05 },
  })),
  { t: 2.25, right: null, rate: 3, torso: {} },
  { t: 3.2 },
];

/** 仕草の表(うなずき以外) */
export const GESTURES: Record<Exclude<GestureName, "nod">, { name: string; steps: Step[] }> = {
  bow: { name: "bow", steps: BOW },
  tilt: { name: "tilt", steps: TILT },
  hand_chest: { name: "hand_chest", steps: HAND_CHEST },
  hand_mouth: { name: "hand_mouth", steps: HAND_MOUTH },
  think: { name: "think", steps: THINK },
  present: { name: "present", steps: PRESENT },
  wave: { name: "wave", steps: WAVE },
};

// ── 出しすぎない仕組み ──

/** 歯車の「仕草の量」 */
export type GestureLevel = "none" | "low" | "normal" | "high";

/** 言葉からの推測(guess)で来た仕草を出す割合。タグ(tag)は量が「なし」でなければいつも出す */
export const GUESS_RATE: Record<GestureLevel, number> = { none: 0, low: 0.4, normal: 0.7, high: 1 };

/** 仕草どうしの間隔(秒)と、1 ターン(マスターの 1 回の送信への返事)で出す上限 */
export const GESTURE_GAP_SEC = 4;
export const GESTURE_PER_TURN = 2;

/**
 * 仕草を出すかどうかを決める門番。1 ターンに最大 2 回、前の仕草から 4 秒は空ける、同じ仕草を続けない。
 * 推測から来た仕草は「仕草の量」の割合で間引く。試す(test)はいつも通す
 */
export class GestureGate {
  level: GestureLevel = "low";
  private lastAt = -Infinity;
  private last: GestureName | null = null;
  private count = 0;

  /** random はテストで決まった並びに差し替えられるようにしている */
  constructor(private readonly random: () => number = Math.random) {}

  /** 新しいターンが始まった(マスターが送信した) */
  newTurn(): void {
    this.count = 0;
  }

  /** 時刻 t(秒)に、この仕草を出してよいか。出すと決めたら記録する */
  allow(name: GestureName, source: GestureSource, t: number): boolean {
    if (source !== "test") {
      if (this.level === "none") return false;
      if (this.count >= GESTURE_PER_TURN) return false;
      if (t - this.lastAt < GESTURE_GAP_SEC) return false;
      if (name === this.last) return false;
      if (source === "guess" && this.random() >= GUESS_RATE[this.level]) return false;
    }
    this.lastAt = t;
    this.last = name;
    this.count++;
    return true;
  }
}

/** 文字列が仕草の名前か(合図や設定から来た値を確かめる) */
export function isGestureName(v: string): v is GestureName {
  return (GESTURE_NAMES as readonly string[]).includes(v);
}

/** 文字列を「仕草の量」にする。知らない値は「控えめ」 */
export function toGestureLevel(v: string): GestureLevel {
  return v === "none" || v === "normal" || v === "high" ? v : "low";
}
