// カメラの構図と見る向きの計算(camera.ts)の試験。ADR 0122 PR2
import { describe, expect, it } from "vitest";
import {
  clampView,
  DEFAULT_VIEW,
  dragView,
  framePreset,
  isDefaultView,
  orbitPosition,
  toCameraPreset,
  VIEW_LIMITS,
  wheelView,
  type BodyHeights,
} from "./camera";

const body: BodyHeights = { head: 1.45, neck: 1.35, chest: 1.15, foot: 0 };
const FOV = 30;

/** 画面の縦の範囲(m)。構図の targetY と距離から逆に出す */
function visible(targetY: number, distance: number) {
  const half = distance * Math.tan(((FOV / 2) * Math.PI) / 180);
  return { bottom: targetY - half, top: targetY + half };
}

describe("構図", () => {
  it("全身は足元から頭の上まで入る", () => {
    const f = framePreset("full", body, FOV);
    const v = visible(f.targetY, f.distance);
    expect(v.bottom).toBeLessThan(body.foot);
    expect(v.top).toBeGreaterThan(body.head + 0.14);
  });

  it("全身 → 胸から上 → 顔の順に近づく", () => {
    const full = framePreset("full", body, FOV).distance;
    const bust = framePreset("bust", body, FOV).distance;
    const face = framePreset("face", body, FOV).distance;
    expect(full).toBeGreaterThan(bust);
    expect(bust).toBeGreaterThan(face);
  });

  it("頭の上に吹き出しのための余白が残る", () => {
    for (const p of ["full", "bust", "face"] as const) {
      const f = framePreset(p, body, FOV);
      const v = visible(f.targetY, f.distance);
      const headFromTop = (v.top - (body.head + 0.14)) / (v.top - v.bottom);
      expect(headFromTop).toBeGreaterThan(0.18);
    }
  });

  it("背の低いモデルでも同じ割合で映る(骨の高さから決める)", () => {
    const small: BodyHeights = { head: 0.9, neck: 0.84, chest: 0.72, foot: 0 };
    const a = framePreset("full", body, FOV);
    const b = framePreset("full", small, FOV);
    expect(b.distance).toBeLessThan(a.distance);
  });

  it("知らない構図の名前は全身", () => {
    expect(toCameraPreset("knee")).toBe("full");
    expect(toCameraPreset("face")).toBe("face");
  });
});

describe("見る向き", () => {
  it("範囲の外は収め、数でない値は正面に戻す", () => {
    expect(clampView({ yaw: 180, pitch: -40, zoom: 10 })).toEqual({
      yaw: VIEW_LIMITS.yaw,
      pitch: VIEW_LIMITS.pitchMin,
      zoom: VIEW_LIMITS.zoomMax,
    });
    expect(clampView({ yaw: Number.NaN })).toEqual(DEFAULT_VIEW);
  });

  it("ホイールを奥へ回すと寄り、手前へ回すと引く", () => {
    expect(wheelView(DEFAULT_VIEW, -100).zoom).toBeLessThan(1);
    expect(wheelView(DEFAULT_VIEW, 100).zoom).toBeGreaterThan(1);
  });

  it("右へドラッグすると yaw が減り、下へドラッグすると上から見下ろす", () => {
    const v = dragView(DEFAULT_VIEW, 20, 10);
    expect(v.yaw).toBeLessThan(0);
    expect(v.pitch).toBeGreaterThan(0);
  });

  it("正面は +Z の水平、寄りで距離が縮む", () => {
    const [x, y, z] = orbitPosition(1, 4, DEFAULT_VIEW);
    expect(x).toBeCloseTo(0);
    expect(y).toBeCloseTo(1);
    expect(z).toBeCloseTo(4);
    const near = orbitPosition(1, 4, { ...DEFAULT_VIEW, zoom: 0.5 });
    expect(near[2]).toBeCloseTo(2);
  });

  it("正面かどうか", () => {
    expect(isDefaultView(DEFAULT_VIEW)).toBe(true);
    expect(isDefaultView({ yaw: 10, pitch: 0, zoom: 1 })).toBe(false);
  });
});
