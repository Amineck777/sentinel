// 腕の IK・手の置き場所・指の形のテスト(ADR 0121)。
// 見た目はテストで確かめられないので、「手が目標に届く」「肘が体の外に出る」など形の決まりだけを見る。
import * as THREE from "three";
import { describe, expect, it } from "vitest";
import type { AvatarState } from "../cueChannel";
import { POSE } from "../pose";
import { armPoseFor } from "./armPoses";
import { blendShapeInto, cloneShape, FINGERS, HAND_SHAPES } from "./hands";
import { MAX_REACH, rotationBetweenFrames, solveTwoBone } from "./ik";

/** すべての状態(pose.ts の表は全状態を持つので、そのキーを使う) */
const AVATAR_STATES = Object.keys(POSE) as AvatarState[];

const v = (x: number, y: number, z: number) => new THREE.Vector3(x, y, z);

describe("solveTwoBone(2 段 IK)", () => {
  const shoulder = v(0.2, 1.4, 0);

  it("届く目標なら、手首は目標に一致し、骨の長さも保たれる", () => {
    const target = v(0.1, 1.1, 0.15);
    const { elbow, wrist } = solveTwoBone(shoulder, 0.25, 0.23, target, v(1, 0, -1));
    expect(wrist.distanceTo(target)).toBeLessThan(1e-6);
    expect(elbow.distanceTo(shoulder)).toBeCloseTo(0.25, 6);
    expect(elbow.distanceTo(wrist)).toBeCloseTo(0.23, 6);
  });

  it("肘は pole の側へ出る", () => {
    const target = v(0.05, 1.0, 0.2);
    const out = solveTwoBone(shoulder, 0.25, 0.23, target, v(1, 0, 0)).elbow;
    const back = solveTwoBone(shoulder, 0.25, 0.23, target, v(-1, 0, 0)).elbow;
    // 外(+x)を指定した肘は、内(-x)を指定した肘より外にある
    expect(out.x).toBeGreaterThan(back.x);
  });

  it("遠すぎる目標は、腕を伸ばし切らずに手前で止める", () => {
    const target = v(0.2, 0, 0); // 肩から 1.4 下。腕の長さ 0.48 では届かない
    const { wrist } = solveTwoBone(shoulder, 0.25, 0.23, target, v(0, 0, -1));
    expect(wrist.distanceTo(shoulder)).toBeCloseTo(0.48 * MAX_REACH, 6);
    // 向きは目標の方向のまま(真下)
    expect(wrist.x).toBeCloseTo(0.2, 6);
  });

  it("pole が肩→手首の線と平行でも、数が壊れない", () => {
    const { elbow } = solveTwoBone(shoulder, 0.25, 0.23, v(0.2, 1.0, 0), v(0, -1, 0));
    expect(Number.isFinite(elbow.x + elbow.y + elbow.z)).toBe(true);
  });
});

describe("rotationBetweenFrames(向きの組を回す回転)", () => {
  it("向きと面の向きの両方が、目標の組に重なる", () => {
    const q = rotationBetweenFrames(v(1, 0, 0), v(0, -1, 0), v(0, -1, 0), v(-1, 0, 0));
    expect(
      v(1, 0, 0)
        .applyQuaternion(q)
        .distanceTo(v(0, -1, 0)),
    ).toBeLessThan(1e-6);
    expect(
      v(0, -1, 0)
        .applyQuaternion(q)
        .distanceTo(v(-1, 0, 0)),
    ).toBeLessThan(1e-6);
  });

  it("面の向きが骨の向きと垂直でなくても、垂直な成分だけで決まる", () => {
    const q = rotationBetweenFrames(v(1, 0, 0), v(0.5, -1, 0), v(0, 0, 1), v(0, -1, 0.3));
    expect(
      v(1, 0, 0)
        .applyQuaternion(q)
        .distanceTo(v(0, 0, 1)),
    ).toBeLessThan(1e-6);
  });
});

describe("armPoseFor(状態ごとの手)", () => {
  it("手を組む設定では、待機の右手が体の右側・左手が左側で、どちらも体の前", () => {
    const pose = armPoseFor("idle", "folded");
    expect(pose.right.at[0]).toBeLessThan(0);
    expect(pose.left.at[0]).toBeGreaterThan(0);
    expect(pose.right.at[2]).toBeGreaterThan(0);
    // 左手が上(手前)に重なる
    expect(pose.left.at[2]).toBeGreaterThan(pose.right.at[2]);
  });

  it("どの状態でも、肘は外へ逃がす(体に刺さらない)", () => {
    for (const state of AVATAR_STATES) {
      for (const idle of ["folded", "down"] as const) {
        const pose = armPoseFor(state, idle);
        // 考え中の左手は右肘を支えるので、肘は自分の側(左)へ出せば十分
        expect(pose.left.pole[0]).toBeGreaterThan(0);
        expect(pose.right.pole[0]).toBeLessThan(0);
      }
    }
  });

  it("腕を下ろす設定では、どの状態でも下ろしたまま", () => {
    for (const state of AVATAR_STATES) {
      expect(armPoseFor(state, "down").left.base).toBe("hang");
    }
  });

  it("うとうと・居眠りでは、組んだ手が下がる", () => {
    const idle = armPoseFor("idle", "folded").left.at[1];
    expect(armPoseFor("drowsy", "folded").left.at[1]).toBeLessThan(idle);
    expect(armPoseFor("sleeping", "folded").left.at[1]).toBeLessThan(
      armPoseFor("drowsy", "folded").left.at[1],
    );
  });
});

describe("指の形", () => {
  it("目標の形へ少しずつ近づき、k = 1 で一致する", () => {
    const cur = cloneShape(HAND_SHAPES.flat);
    blendShapeInto(cur, HAND_SHAPES.looseFist, 0.5);
    expect(cur.Index[0]).toBeGreaterThan(HAND_SHAPES.flat.Index[0]);
    expect(cur.Index[0]).toBeLessThan(HAND_SHAPES.looseFist.Index[0]);
    blendShapeInto(cur, HAND_SHAPES.looseFist, 1);
    for (const f of FINGERS) expect(cur[f]).toEqual([...HAND_SHAPES.looseFist[f]]);
  });
});
