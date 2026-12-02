// 指の形(ADR 0121。学習ノート 36)。
// 指は「付け根・中・先」の 3 つの関節を、手のひらの側へどれだけ曲げるか(ラジアン)で表す。
// 形から形へは、毎フレーム少しずつ近づけて移る(armRig.ts)。three.js は使わない。

/** 指の名前(VRM の骨の名前の一部)。親指だけ関節の名前が違う */
export const FINGERS = ["Thumb", "Index", "Middle", "Ring", "Little"] as const;
export type Finger = (typeof FINGERS)[number];

/** 指ごとの関節の名前(根元から順)。VRM 0.x の親指の名前は three-vrm がこの名前にそろえてくれる */
export const JOINTS: Record<Finger, readonly [string, string, string]> = {
  Thumb: ["ThumbMetacarpal", "ThumbProximal", "ThumbDistal"],
  Index: ["IndexProximal", "IndexIntermediate", "IndexDistal"],
  Middle: ["MiddleProximal", "MiddleIntermediate", "MiddleDistal"],
  Ring: ["RingProximal", "RingIntermediate", "RingDistal"],
  Little: ["LittleProximal", "LittleIntermediate", "LittleDistal"],
};

/** 1 本の指の 3 関節の曲げ(ラジアン。+ で手のひらの側へ曲がる) */
export type Curl = readonly [number, number, number];
/** 手の形 = 5 本の指の曲げ */
export type HandShape = Record<Finger, Curl>;

/** 手の形の名前 */
export type HandShapeName = "relaxed" | "together" | "looseFist" | "flat";

/**
 * 手の形の表。調整するときはここを直す(MAINTENANCE.md「仕草と手の動き」)。
 * - relaxed: 力を抜いた手。指が少し丸まる
 * - together: 手を組むときの手。指をそろえて軽く曲げる
 * - looseFist: 軽く握る(顎に手を当てるとき)
 * - flat: 手のひらを伸ばす(手で示すとき。PR3 の仕草で使う)
 */
export const HAND_SHAPES: Record<HandShapeName, HandShape> = {
  relaxed: {
    Thumb: [0.1, 0.15, 0.2],
    Index: [0.2, 0.3, 0.2],
    Middle: [0.25, 0.35, 0.25],
    Ring: [0.3, 0.4, 0.25],
    Little: [0.35, 0.45, 0.3],
  },
  together: {
    Thumb: [0.15, 0.2, 0.15],
    Index: [0.12, 0.18, 0.12],
    Middle: [0.15, 0.2, 0.15],
    Ring: [0.18, 0.22, 0.15],
    Little: [0.2, 0.25, 0.18],
  },
  looseFist: {
    Thumb: [0.3, 0.4, 0.4],
    Index: [0.9, 1.1, 0.7],
    Middle: [1.0, 1.2, 0.75],
    Ring: [1.05, 1.2, 0.75],
    Little: [1.1, 1.2, 0.75],
  },
  flat: {
    Thumb: [0.05, 0.05, 0.05],
    Index: [0.03, 0.05, 0.03],
    Middle: [0.03, 0.05, 0.03],
    Ring: [0.05, 0.05, 0.03],
    Little: [0.06, 0.06, 0.04],
  },
};

/** 手の形を、目標の形へ k(0〜1)だけ近づける。in-place で書き換える(毎フレーム呼ぶので作り直さない) */
export function blendShapeInto(
  current: Record<Finger, number[]>,
  goal: HandShape,
  k: number,
): void {
  for (const f of FINGERS) {
    const c = current[f];
    for (let i = 0; i < 3; i++) c[i] += (goal[f][i] - c[i]) * k;
  }
}

/** 形の写しを作る(書き換えてよい配列で) */
export function cloneShape(shape: HandShape): Record<Finger, number[]> {
  const out = {} as Record<Finger, number[]>;
  for (const f of FINGERS) out[f] = [...shape[f]];
  return out;
}
