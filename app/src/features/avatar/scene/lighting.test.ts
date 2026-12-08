// 照明の値の計算(lighting.ts)と描画の歯止め(renderBudget.ts)の試験。ADR 0122 PR1
import { describe, expect, it } from "vitest";
import {
  DEFAULT_LIGHT_CUSTOM,
  keyDirection,
  kelvinToRgb,
  LIGHT_FLOOR,
  lightForTime,
  mixLight,
  resolveLight,
  sanitizeCustom,
  TIME_PRESETS,
  timeOfDayAt,
  toLightPreset,
} from "./lighting";
import {
  effectiveFps,
  FpsMeter,
  HIT_ALPHA,
  renderPixelRatio,
  SHADOW_MAX_OPACITY,
  toFpsCap,
} from "./renderBudget";

const at = (h: number, m = 0) => h * 60 + m;

describe("時間帯", () => {
  it("朝 6 時・昼 10 時・夕 16 時・夜 19 時で切り替わる", () => {
    expect(timeOfDayAt(at(5, 59))).toBe("night");
    expect(timeOfDayAt(at(6))).toBe("morning");
    expect(timeOfDayAt(at(12))).toBe("day");
    expect(timeOfDayAt(at(17))).toBe("evening");
    expect(timeOfDayAt(at(23))).toBe("night");
    expect(timeOfDayAt(at(0))).toBe("night");
  });

  it("境目から離れていればプリセットそのまま", () => {
    expect(lightForTime(at(13))).toEqual(TIME_PRESETS.day);
    expect(lightForTime(at(2))).toEqual(TIME_PRESETS.night);
  });

  it("境目ちょうどは前後のプリセットの半分ずつ、30 分前後で片方だけになる", () => {
    const half = lightForTime(at(10));
    const mid = (TIME_PRESETS.morning.keyIntensity + TIME_PRESETS.day.keyIntensity) / 2;
    expect(half.keyIntensity).toBeCloseTo(mid);
    expect(lightForTime(at(9, 30))).toEqual(mixLight(TIME_PRESETS.morning, TIME_PRESETS.day, 0));
    expect(lightForTime(at(10, 30)).keyIntensity).toBeCloseTo(TIME_PRESETS.day.keyIntensity);
  });

  it("1 分ごとの変化は小さい(ぱっと変わらない)", () => {
    for (let m = 0; m < 1440; m++) {
      const a = lightForTime(m);
      const b = lightForTime(m + 1);
      expect(Math.abs(a.keyIntensity - b.keyIntensity)).toBeLessThan(0.05);
      expect(Math.abs(a.keyKelvin - b.keyKelvin)).toBeLessThan(60);
    }
  });
});

describe("設定から光を決める", () => {
  const noon = new Date(2026, 11, 8, 13, 0);

  it("auto は時計に、固定プリセットは時刻に関係なくそのプリセット", () => {
    expect(resolveLight("auto", DEFAULT_LIGHT_CUSTOM, noon)).toEqual(TIME_PRESETS.day);
    expect(resolveLight("night", DEFAULT_LIGHT_CUSTOM, noon)).toEqual(TIME_PRESETS.night);
  });

  it("custom は自分の値を使い、色は昼のもの", () => {
    const p = resolveLight("custom", { ...DEFAULT_LIGHT_CUSTOM, keyKelvin: 3000 }, noon);
    expect(p.keyKelvin).toBe(3000);
    expect(p.skyColor).toBe(TIME_PRESETS.day.skyColor);
  });

  it("範囲の外や数でない値は収める", () => {
    const c = sanitizeCustom({ keyIntensity: 99, keyAzimuth: Number.NaN, ambientIntensity: 0 });
    expect(c.keyIntensity).toBe(5);
    expect(c.keyAzimuth).toBe(DEFAULT_LIGHT_CUSTOM.keyAzimuth);
    expect(c.ambientIntensity).toBeGreaterThanOrEqual(LIGHT_FLOOR.ambientIntensity);
  });

  it("知らないプリセット名は auto", () => {
    expect(toLightPreset("sunset")).toBe("auto");
    expect(toLightPreset("evening")).toBe("evening");
  });
});

describe("光の向きと色", () => {
  it("方位 0・高さ 0 は正面(+Z)、方位 90 は右(+X)、高さ 90 は真上", () => {
    const close = (v: number[], w: number[]) => v.forEach((x, i) => expect(x).toBeCloseTo(w[i]));
    close(keyDirection(0, 0), [0, 0, 1]);
    close(keyDirection(90, 0), [1, 0, 0]);
    close(keyDirection(0, 90), [0, 1, 0]);
  });

  it("色温度が低いほど赤く、6500K はほぼ白", () => {
    const [r1, , b1] = kelvinToRgb(2700);
    expect(r1).toBe(1);
    expect(b1).toBeLessThan(0.7);
    kelvinToRgb(6500).forEach((c) => expect(c).toBeGreaterThan(0.95));
  });
});

describe("描画の歯止め", () => {
  it("FPS は状態ごとの値と上限の小さいほう。居眠りの 10 はそのまま", () => {
    expect(effectiveFps(60, 45)).toBe(45);
    expect(effectiveFps(10, 45)).toBe(10);
  });

  it("FPS の上限は選択肢のどれかに読み替える", () => {
    expect(toFpsCap(45)).toBe(45);
    expect(toFpsCap(50)).toBe(45);
    expect(toFpsCap(1000)).toBe(60);
    expect(toFpsCap(Number.NaN)).toBe(45);
  });

  it("描く解像度の倍率は 1.5 まで", () => {
    expect(renderPixelRatio(1)).toBe(1);
    expect(renderPixelRatio(3)).toBe(1.5);
    expect(renderPixelRatio(0)).toBe(1);
  });

  it("足元の影はクリック透過の当たりより薄い", () => {
    expect(SHADOW_MAX_OPACITY * 255).toBeLessThan(HIT_ALPHA);
  });

  it("FPS の計測は 1 秒ごとに描いた回数", () => {
    const m = new FpsMeter();
    for (let t = 1; t <= 1100; t += 1000 / 30) m.tick(t);
    expect(m.fps).toBeGreaterThan(28);
    expect(m.fps).toBeLessThan(32);
  });
});
