// アバターに触れる機能の部品(押し方の見分け・部位の判定・反応の表・触れたときの動き)のテスト。
// どれも three.js や窓を使わない純粋な計算なので、座標と時刻を渡すだけで確かめられる。
import { describe, expect, it } from "vitest";
import { motionOffset, Posture } from "./pose";
import { cursorCss, hoverCursor, pettingCursor } from "./touchCursor";
import { GESTURE, GestureTracker } from "./touchGesture";
import { classifyPoint, distanceToSegment, isHairMaterialName, type BoneMap } from "./touchParts";
import { reactionOf } from "./touchReactions";

/** 押す → 動きの列 → 離す、をまとめて流し、途中の知らせと結果を返す */
function run(
  strokeable: boolean,
  points: [number, number][],
  heldMs = 200,
): { steps: string[]; end: string } {
  const g = new GestureTracker();
  g.start(100, 100, 0, strokeable);
  const steps = points.map(([x, y]) => g.move(x, y).kind);
  return { steps, end: g.end(heldMs).kind };
}

describe("GestureTracker(押し方の見分け)", () => {
  it("すぐ離してほとんど動かさなければタッチ", () => {
    expect(run(false, [[102, 101]]).end).toBe("tap");
    expect(run(true, []).end).toBe("tap");
  });

  it("頭以外は 6px 動いたら窓の移動になり、そのあとは何も返さない", () => {
    const r = run(false, [
      [103, 100],
      [100 + GESTURE.MOVE_PX, 100],
      [140, 100],
    ]);
    expect(r.steps).toEqual(["none", "drag", "none"]);
    expect(r.end).toBe("none");
  });

  it("頭の上で小さく往復すると撫で。2回向きが変わった所から往復ごとに知らせる", () => {
    const r = run(true, [
      [120, 100], // 右へ(向きが決まる)
      [90, 100], // 左へ戻った: 1回目の切り返し
      [125, 100], // 右へ: 2回目 → 撫で
      [95, 100], // 3回目
    ]);
    expect(r.steps).toEqual(["none", "none", "stroke", "stroke"]);
    expect(r.end).toBe("stroke-end");
  });

  it("縦に往復しても撫でになる", () => {
    const r = run(true, [
      [100, 120],
      [100, 90],
      [100, 125],
    ]);
    expect(r.steps.at(-1)).toBe("stroke");
  });

  it("手ぶれ(切り返しが小さい)は往復に数えない", () => {
    const r = run(true, [
      [115, 100],
      [111, 100], // 4px しか戻っていない
      [116, 100],
    ]);
    expect(r.steps).not.toContain("stroke");
  });

  it("頭から押しても、一方向へ大きく動かせば窓の移動", () => {
    const r = run(true, [
      [130, 100],
      [100 + GESTURE.STROKE_SPAN_PX, 100],
    ]);
    expect(r.steps).toEqual(["none", "drag"]);
  });

  it("撫でている最中は、少しずれても移動にしない", () => {
    const r = run(true, [
      [120, 100],
      [90, 100],
      [125, 100], // ここで撫でになる
      [100 + GESTURE.STROKE_SPAN_PX + 10, 100], // 最初の範囲は超えたが、撫で中は 2 倍まで許す
    ]);
    expect(r.steps).not.toContain("drag");
  });

  it("動かさずに長く押せば長押し", () => {
    expect(run(false, [], GESTURE.HOLD_MS + 1).end).toBe("hold");
  });

  it("頭の上で少しもぞもぞしただけなら何もしない", () => {
    expect(run(true, [[110, 100]]).end).toBe("none");
  });

  it("押している最中だけ active(窓の移動が始まったら false)", () => {
    const g = new GestureTracker();
    expect(g.active).toBe(false);
    g.start(0, 0, 0, false);
    expect(g.active).toBe(true);
    g.move(20, 0);
    expect(g.active).toBe(false);
  });
});

/** 立っている人の骨のおおよその位置(メートル。+Z が顔の前) */
const BONES: BoneMap = {
  hips: { x: 0, y: 0.9, z: 0 },
  spine: { x: 0, y: 1.0, z: 0 },
  chest: { x: 0, y: 1.15, z: 0 },
  neck: { x: 0, y: 1.4, z: 0 },
  head: { x: 0, y: 1.48, z: 0 },
  leftShoulder: { x: 0.04, y: 1.36, z: 0 },
  leftUpperArm: { x: 0.16, y: 1.34, z: 0 },
  leftLowerArm: { x: 0.2, y: 1.1, z: 0 },
  leftHand: { x: 0.22, y: 0.88, z: 0 },
  leftUpperLeg: { x: 0.09, y: 0.85, z: 0 },
  leftLowerLeg: { x: 0.09, y: 0.48, z: 0 },
  leftFoot: { x: 0.09, y: 0.08, z: 0 },
};

describe("classifyPoint(部位の判定)", () => {
  const at = (x: number, y: number, z = 0.08) => classifyPoint({ x, y, z }, BONES);

  it("頭のてっぺんは頭、顔の前は顔・頬、後ろ頭は髪", () => {
    expect(at(0, 1.64, 0.02)).toBe("head");
    expect(at(0.03, 1.53, 0.09)).toBe("face");
    expect(at(0, 1.53, -0.09)).toBe("hair");
  });

  it("頭の高さでも横に大きく離れていれば髪(ツインテールの根元など)", () => {
    expect(at(0.16, 1.62, 0)).toBe("hair");
  });

  it("胴は上から胸・お腹・腰", () => {
    expect(at(0, 1.25)).toBe("chest");
    expect(at(0, 1.05)).toBe("belly");
    expect(at(0.02, 0.92)).toBe("hip");
  });

  it("腕・手・脚・肩", () => {
    expect(at(0.18, 1.2, 0.02)).toBe("arm");
    expect(at(0.23, 0.82, 0.02)).toBe("hand");
    expect(at(0.1, 0.6, 0.06)).toBe("leg");
    expect(at(0.1, 1.38, 0.02)).toBe("shoulder");
  });

  it("髪のマテリアルに当たったら、頭から離れていても髪(背中まで届く長い髪)", () => {
    expect(classifyPoint({ x: 0, y: 1.1, z: -0.1 }, BONES, true)).toBe("hair");
  });

  it("骨が無いモデルは「体」", () => {
    expect(classifyPoint({ x: 0, y: 1, z: 0 }, {})).toBe("body");
  });

  it("線分までの距離は端を越えない", () => {
    const a = { x: 0, y: 0, z: 0 };
    const b = { x: 1, y: 0, z: 0 };
    expect(distanceToSegment({ x: 0.5, y: 1, z: 0 }, a, b)).toBeCloseTo(1);
    expect(distanceToSegment({ x: 2, y: 0, z: 0 }, a, b)).toBeCloseTo(1);
  });

  it("髪らしいマテリアル名", () => {
    expect(isHairMaterialName("N00_000_Hair_00_HAIR (Instance)")).toBe(true);
    expect(isHairMaterialName("前髪")).toBe(true);
    expect(isHairMaterialName("Body_SKIN")).toBe(false);
  });
});

describe("reactionOf(部位 × 押し方 → 反応)", () => {
  it("どの部位でもタッチには反応する(断る部位は無い)", () => {
    for (const part of ["head", "chest", "hip", "leg", "body"] as const) {
      expect(reactionOf(part, "tap")).not.toBeNull();
    }
  });

  it("頭の長押しは撫でと同じ、それ以外の長押しは何もしない", () => {
    expect(reactionOf("head", "hold")).toEqual(reactionOf("head", "stroke"));
    expect(reactionOf("arm", "hold")).toBeNull();
  });
});

describe("触れたときの動き(pose.ts)", () => {
  it("始まりと終わりは 0(急に跳ねない)", () => {
    for (const m of ["turn", "shy", "flinch"] as const) {
      expect(motionOffset(m, 0)).toEqual({ headX: 0, headY: 0, headZ: 0, spineX: 0 });
      expect(motionOffset(m, 1)).toEqual({ headX: 0, headY: 0, headZ: 0, spineX: 0 });
    }
  });

  it("驚いたら身を引く(背中と頭がうしろへ)", () => {
    const m = motionOffset("flinch", 0.5);
    expect(m.spineX).toBeLessThan(0);
    expect(m.headX).toBeLessThan(0);
  });

  it("撫でられている間は頭が傾き、やめると戻る", () => {
    const p = new Posture(() => 0.5);
    const still = p.update("idle", 0, 0, 0, 0).head.z;
    p.petting = true;
    for (let i = 1; i <= 60; i++) p.update("idle", i / 30, 1 / 30, 0, 0);
    const petted = p.update("idle", 2, 1 / 30, 0, 0).head.z;
    expect(petted - still).toBeGreaterThan(0.05);
    p.petting = false;
    for (let i = 1; i <= 120; i++) p.update("idle", 2 + i / 30, 1 / 30, 0, 0);
    expect(Math.abs(p.update("idle", 6.03, 1 / 30, 0, 0).head.z - still)).toBeLessThan(0.05);
  });
});

describe("手のカーソル(touchCursor.ts)", () => {
  it("頭・髪は手のひら、ほかの部位は指、体の外はいつもの矢印", () => {
    expect(hoverCursor("head")).toBe("palm");
    expect(hoverCursor("hair")).toBe("palm");
    expect(hoverCursor("chest")).toBe("point");
    expect(hoverCursor(null)).toBe("default");
  });

  it("撫での往復ごとに手のひらの傾きが入れ替わる", () => {
    expect(pettingCursor(2)).not.toBe(pettingCursor(3));
    expect(pettingCursor(2)).toBe(pettingCursor(4));
  });

  it("絵は SVG の data URL で、クリックの点と代わりのカーソルが付く", () => {
    expect(cursorCss("point")).toMatch(/^url\("data:image\/svg\+xml,.+"\) 16 3, pointer$/);
    expect(cursorCss("palm")).toMatch(/\) 24 26, grab$/);
    expect(cursorCss("default")).toBe("");
  });
});
