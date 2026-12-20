// 足元の声の輪(ADR 0128 PR2)の計算。three.js の描画はブラウザで確かめる
import { describe, expect, it } from "vitest";
import { HIT_ALPHA } from "./renderBudget";
import {
  BAR_MAX_H,
  RING_BARS,
  RING_MAX_OPACITY,
  barHeight,
  levelFromMouth,
  ringStrength,
  ringWaves,
} from "./voiceRing";

describe("声の輪", () => {
  it("輪の濃さはクリックの当たりより薄い(輪の上のクリックは下のアプリへ通る)", () => {
    expect(RING_MAX_OPACITY * 255).toBeLessThan(HIT_ALPHA);
    for (const s of ["idle", "speaking", "listening", "thinking", "error"] as const) {
      expect(ringStrength(s)).toBeLessThanOrEqual(1);
    }
  });

  it("棒が伸びるのは話す・聞く間だけ", () => {
    expect(ringWaves("speaking")).toBe(true);
    expect(ringWaves("listening")).toBe(true);
    expect(ringWaves("thinking")).toBe(false);
    expect(ringWaves("sleeping")).toBe(false);
  });

  it("口の開きを 0〜1 の大きさにする", () => {
    expect(levelFromMouth({ aa: 0, ih: 0, ou: 0, ee: 0, oh: 0 })).toBe(0);
    expect(levelFromMouth({ aa: 0.5, ih: 0, ou: 0, ee: 0, oh: 0 })).toBeCloseTo(0.65);
    expect(levelFromMouth({ aa: 1, ih: 1, ou: 0, ee: 0, oh: 0 })).toBe(1);
  });

  it("声が大きいほど棒が伸び、最長を超えない。棒ごとに高さが違う", () => {
    const quiet = barHeight(3, 1, 0);
    const loud = Array.from({ length: RING_BARS }, (_, i) => barHeight(i, 1, 1));
    for (const h of loud) {
      expect(h).toBeGreaterThanOrEqual(quiet);
      expect(h).toBeLessThanOrEqual(BAR_MAX_H);
    }
    expect(new Set(loud.map((h) => h.toFixed(4))).size).toBeGreaterThan(RING_BARS / 2);
  });
});
