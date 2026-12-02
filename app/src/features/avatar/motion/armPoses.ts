// 状態ごとの手の置き場所(ADR 0121。学習ノート 36)。
// 腕の角度ではなく「手首をどこに置き、手をどちらへ向けるか」で書く。腕の角度は IK(ik.ts)が出す。
// こうしておくと、腕の長さや体格が違うモデルに替えても同じ表で済む。three.js は使わない。
//
// 座標は「体の向き」で書く(キャラから見て): [x, u, f]
//   x = キャラの左が +(右手は x がマイナスの側にある)
//   u = 上が +
//   f = 前(カメラの側)が +
// 長さの単位は「肩幅」(左右の上腕の付け根の間の距離)。モデルの大きさが違っても同じ値で済む。

import type { AvatarState } from "../cueChannel";
import type { HandShapeName } from "./hands";

export type Vec3 = readonly [number, number, number];

/**
 * 手首の位置の基準点。
 * - hips / chest / head: その骨の位置から at だけずらした所
 * - hang: 肩から腕の長さの 95% だけ真下に下ろした所から at だけずらした所(腕を下ろす姿勢)
 */
export type Base = "hips" | "chest" | "head" | "hang";

/** 片手の置き方 */
export type HandGoal = {
  base: Base;
  /** 基準点からのずれ(肩幅が単位) */
  at: Vec3;
  /** 手の向き(手首から中指の付け根への向き) */
  along: Vec3;
  /** 手のひらが向く方向 */
  palm: Vec3;
  /** 肘を出したい方向(肩から見て) */
  pole: Vec3;
  /** 指の形 */
  shape: HandShapeName;
};

export type ArmPose = { left: HandGoal; right: HandGoal };

/** 待機ポーズの種類(歯車の「待機ポーズ」) */
export type IdlePose = "folded" | "down";

// ── 手を前で組む(メイドの立ち方)。右手が下(体の側)、左手が上に重なる ──
// 手首はおへその少し下(腰の骨から肩幅 0.25 上)、体の前(肩幅 0.55 前)。
// 両手とも指先は反対側の下へ向け、手のひらは体の側へ向ける。肘は外・少し後ろへ逃がす
const FOLDED: ArmPose = {
  right: {
    base: "hips",
    at: [-0.2, 0.25, 0.55],
    along: [0.85, -0.45, 0.1],
    palm: [0, 0.1, -1],
    pole: [-1, -0.3, -0.6],
    shape: "together",
  },
  left: {
    base: "hips",
    at: [0.2, 0.28, 0.62],
    along: [-0.85, -0.45, 0.15],
    palm: [0, 0.1, -1],
    pole: [1, -0.3, -0.6],
    shape: "together",
  },
};

/** 組んだ手の高さと前後だけを変えた形(うとうと・居眠りで手が下がる、など) */
function shifted(pose: ArmPose, du: number, df: number, dx = 0): ArmPose {
  const move = (g: HandGoal, sign: number): HandGoal => ({
    ...g,
    at: [g.at[0] + dx * sign, g.at[1] + du, g.at[2] + df],
  });
  return { left: move(pose.left, 1), right: move(pose.right, -1) };
}

// ── 腕を下ろす(これまでの姿勢)。手のひらは体の側へ、肘は少し後ろへ ──
const DOWN: ArmPose = {
  right: {
    base: "hang",
    at: [-0.12, 0, 0.08],
    along: [0, -1, 0.05],
    palm: [1, 0, 0],
    pole: [-0.3, 0, -1],
    shape: "relaxed",
  },
  left: {
    base: "hang",
    at: [0.12, 0, 0.08],
    along: [0, -1, 0.05],
    palm: [-1, 0, 0],
    pole: [0.3, 0, -1],
    shape: "relaxed",
  },
};

// ── 考え中: 右手を顎へ(軽く握る)、左手は右肘の下に添える ──
const THINKING: ArmPose = {
  right: {
    base: "head",
    at: [-0.05, -0.58, 0.45],
    along: [0.15, 0.85, 0.35],
    palm: [0.6, 0, -0.8],
    pole: [-0.4, -1, 0],
    shape: "looseFist",
  },
  left: {
    base: "chest",
    at: [0, -0.8, 0.6],
    along: [-1, 0.05, 0.3],
    palm: [0, 1, 0],
    pole: [1, -0.5, -0.4],
    shape: "relaxed",
  },
};

// ── 困り(エラー): 胸の前で両手を合わせる ──
const WORRIED: ArmPose = {
  right: {
    base: "chest",
    at: [-0.06, -0.55, 0.6],
    along: [0.3, 0.9, 0.3],
    palm: [1, 0, 0],
    pole: [-1, -1, -0.3],
    shape: "together",
  },
  left: {
    base: "chest",
    at: [0.06, -0.55, 0.6],
    along: [-0.3, 0.9, 0.3],
    palm: [-1, 0, 0],
    pole: [1, -1, -0.3],
    shape: "together",
  },
};

/** 状態ごとの手(設計書「状態ごとの手」の表)。腕を下ろす設定のときは、どの状態でも下ろしたまま */
export function armPoseFor(state: AvatarState, idle: IdlePose): ArmPose {
  if (idle === "down") return DOWN;
  switch (state) {
    case "thinking":
      return THINKING;
    case "error":
      return WORRIED;
    case "listening":
      // 聞いている間は、組んだ手を少しだけ体へ寄せる(きゅっと)
      return shifted(FOLDED, 0.02, -0.03, -0.02);
    case "speaking":
      // 話している間は少し緩める(仕草はここから出る。PR3)
      return shifted(FOLDED, 0, 0.03, 0.04);
    case "drowsy":
      return shifted(FOLDED, -0.08, -0.02);
    case "sleeping":
      return shifted(FOLDED, -0.14, -0.04);
    default:
      return FOLDED;
  }
}
