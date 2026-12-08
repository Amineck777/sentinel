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
    expect(toRoomKind("video")).toBe("gradient");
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

describe("背景のファイルの種類(PR4)", () => {
  it("拡張子から種類を決める", async () => {
    const { kindForFile } = await import("./background");
    expect(kindForFile("C:\\bg\\Room.JPG")).toBe("image");
    expect(kindForFile("sky.hdr")).toBe("hdri");
    expect(kindForFile("room.glb")).toBe("glb");
    expect(kindForFile("room.gltf")).toBeNull();
    expect(toRoomKind("hdri")).toBe("hdri");
  });
});

describe("素材の大きさの歯止め(PR4)", () => {
  it("三角形とテクスチャの上限", async () => {
    const { roomBudgetProblem, MAX_ROOM_TRIANGLES, textureBytes } = await import("./background");
    expect(roomBudgetProblem(1000, textureBytes(2048, 2048))).toBeNull();
    expect(roomBudgetProblem(MAX_ROOM_TRIANGLES + 1, 0)).toMatch(/三角形/);
    expect(roomBudgetProblem(0, textureBytes(4096, 4096) * 5)).toMatch(/テクスチャ/);
  });

  it("HDRI は横 2048 以下に縮め、色は平均になる", async () => {
    const { downsampleRgba, hdriShrinkFactor } = await import("./background");
    expect(hdriShrinkFactor(2048)).toBe(1);
    expect(hdriShrinkFactor(8192)).toBe(4);
    // 4×2 の画像を 2 画素ずつまとめると 2×1
    const data = new Float32Array(4 * 2 * 4);
    for (let i = 0; i < 8; i++) data.set([i, 0, 0, 1], i * 4);
    const s = downsampleRgba(data, 4, 2, 2);
    expect([s.width, s.height]).toEqual([2, 1]);
    expect(s.data[0]).toBeCloseTo((0 + 1 + 4 + 5) / 4);
  });

  it("HDRI の空が青く床が茶色なら、環境光もそうなる", async () => {
    const { hdriAmbientColors } = await import("./background");
    const w = 2;
    const h = 2;
    const data = new Float32Array(w * h * 4);
    data.set([0.2, 0.4, 2.0, 1, 0.2, 0.4, 2.0, 1], 0); // 上の行: 明るい青
    data.set([0.5, 0.3, 0.1, 1, 0.5, 0.3, 0.1, 1], 8); // 下の行: 茶
    const { sky, ground } = hdriAmbientColors(data, w, h);
    expect(sky & 0xff).toBe(255); // 青がいちばん強い
    expect((ground >> 16) & 0xff).toBe(255); // 赤がいちばん強い
  });
});
