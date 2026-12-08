// 背景の計算(background.ts)の試験。ADR 0122 PR3
import { describe, expect, it } from "vitest";
import {
  backgroundBrightness,
  coverUv,
  DEFAULT_ROOM_COLORS,
  fitImageSize,
  MAX_IMAGE_SIDE,
  toBackgroundMode,
  toRoomColors,
  toRoomKind,
} from "./background";
import { TIME_PRESETS } from "./lighting";

describe("設定の読み替え", () => {
  it("知らないモードは透明、知らない種類はグラデーション", () => {
    expect(toBackgroundMode("room")).toBe("room");
    expect(toBackgroundMode("glass")).toBe("transparent");
    expect(toRoomKind("image")).toBe("image");
    expect(toRoomKind("hdri")).toBe("gradient");
  });

  it("色は #rrggbb だけ受け、ほかは初めの色", () => {
    expect(toRoomColors(["#112233", "#445566"])).toEqual(["#112233", "#445566"]);
    expect(toRoomColors(["red", 3])).toEqual(DEFAULT_ROOM_COLORS);
    expect(toRoomColors(null)).toEqual(DEFAULT_ROOM_COLORS);
  });
});

describe("画像の大きさ", () => {
  it("小さい画像は縮めない", () => {
    expect(fitImageSize(1920, 1080)).toBeNull();
  });

  it("大きい画像は長い辺を上限に、縦横比を保って縮める", () => {
    const s = fitImageSize(8000, 4000)!;
    expect(s.width).toBe(MAX_IMAGE_SIDE);
    expect(s.height).toBe(MAX_IMAGE_SIDE / 2);
  });
});

describe("窓いっぱいに切り取る", () => {
  it("横長の画像を縦長の窓に: 左右を同じだけ切る", () => {
    const { repeat, offset } = coverUv(16 / 9, 9 / 16);
    expect(repeat[1]).toBe(1);
    expect(repeat[0]).toBeCloseTo(9 / 16 / (16 / 9));
    expect(offset[0]).toBeCloseTo((1 - repeat[0]) / 2);
  });

  it("縦長の画像を横長の窓に: 上下を切る", () => {
    const { repeat, offset } = coverUv(0.5, 2);
    expect(repeat[0]).toBe(1);
    expect(repeat[1]).toBeCloseTo(0.25);
    expect(offset[1]).toBeCloseTo(0.375);
  });

  it("同じ縦横比なら切らない", () => {
    expect(coverUv(1.5, 1.5)).toEqual({ repeat: [1, 1], offset: [0, 0] });
  });
});

describe("照明に合わせた明るさ", () => {
  it("昼は 1、夜は暗いが下限より明るい", () => {
    const day = TIME_PRESETS.day;
    const night = TIME_PRESETS.night;
    expect(backgroundBrightness(day.keyIntensity, day.ambientIntensity)).toBe(1);
    const n = backgroundBrightness(night.keyIntensity, night.ambientIntensity);
    expect(n).toBeLessThan(0.6);
    expect(n).toBeGreaterThanOrEqual(0.45);
  });
});
