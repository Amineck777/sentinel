// 左上の声のアイコン(ADR 0128)の計算
import { describe, expect, it } from "vitest";
import {
  BARS,
  INNER_R,
  MAX_LEN,
  MIN_LEN,
  barEnd,
  barLength,
  smoothLevel,
  wavesIn,
} from "./voiceCoreMath";

describe("声のアイコン", () => {
  it("波打つのは話す・聞く間だけ", () => {
    expect(wavesIn("speaking")).toBe(true);
    expect(wavesIn("listening")).toBe(true);
    expect(wavesIn("thinking")).toBe(false);
    expect(wavesIn("idle")).toBe(false);
    expect(wavesIn("error")).toBe(false);
  });

  it("声が無ければ棒は最短、大きいほど伸び、最長を超えない", () => {
    for (let i = 0; i < BARS; i++) {
      expect(barLength(i, 1.23, 0)).toBe(MIN_LEN);
      const loud = barLength(i, 1.23, 1);
      expect(loud).toBeGreaterThan(MIN_LEN);
      expect(loud).toBeLessThanOrEqual(MAX_LEN);
      expect(barLength(i, 1.23, 5)).toBe(loud); // 1 を超える大きさは 1 として扱う
    }
  });

  it("同じ大きさでも棒ごとに長さが違う(うねって見える)", () => {
    const lens = new Set(Array.from({ length: BARS }, (_, i) => barLength(i, 0.5, 0.8)));
    expect(lens.size).toBeGreaterThan(BARS / 2);
  });

  it("大きさは上がるとき速く、下がるときゆっくり。小さくなりきったら 0", () => {
    const up = smoothLevel(0, 1);
    const down = 1 - smoothLevel(1, 0);
    expect(up).toBeGreaterThan(down);
    expect(smoothLevel(0.004, 0)).toBe(0);
  });

  it("1 本目は真上、根元から INNER_R + 長さの所が先端", () => {
    const p = barEnd(0, 2);
    expect(p.x).toBeCloseTo(20);
    expect(p.y).toBeCloseTo(20 - INNER_R - 2);
  });
});
