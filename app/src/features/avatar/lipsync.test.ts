// 口パクの純粋ロジック(lipsync.ts)のテスト。文字 → 口の形 → 時刻つきの並び → 毎フレームの重み、の各段を確かめる。
import { describe, expect, it } from "vitest";
import {
  buildTimeline,
  fitText,
  fromTriples,
  sampleTimeline,
  textToVisemes,
  timelineDuration,
} from "./lipsync";

describe("textToVisemes(文字 → 1拍ごとの口の形)", () => {
  it("ひらがなは行ごとの母音になる", () => {
    expect(textToVisemes("あいうえお")).toEqual(["aa", "ih", "ou", "ee", "oh"]);
    expect(textToVisemes("かきくけこ")).toEqual(["aa", "ih", "ou", "ee", "oh"]);
  });

  it("カタカナはひらがなと同じに扱う", () => {
    expect(textToVisemes("マスター")).toEqual(textToVisemes("ますたー"));
  });

  it("小さい文字は直前の拍と合わせて1拍にする(きゃ = 1拍で aa)", () => {
    expect(textToVisemes("きゃ")).toEqual(["aa"]);
    expect(textToVisemes("ふぁ")).toEqual(["aa"]);
  });

  it("長音(ー)は直前の口の形を伸ばす", () => {
    expect(textToVisemes("すー")).toEqual(["ou", "ou"]);
  });

  it("ん・っ は口を閉じる", () => {
    expect(textToVisemes("さん")).toEqual(["aa", null]);
    expect(textToVisemes("きって")).toEqual(["ih", null, "ee"]);
  });

  it("句読点は2拍ぶん口を閉じる", () => {
    expect(textToVisemes("あ、い")).toEqual(["aa", null, null, "ih"]);
  });

  it("漢字は読みが分からないので1文字 = 2拍の仮の母音を順に回す", () => {
    const v = textToVisemes("今日");
    expect(v).toHaveLength(4);
    expect(v.every((x) => x !== null)).toBe(true);
    // 同じ母音が続かない(単調に見えないようにしている)
    expect(new Set(v).size).toBeGreaterThan(1);
  });

  it("英字は母音だけ口を動かし、子音は無視する", () => {
    expect(textToVisemes("Hi")).toEqual(["ih"]);
  });

  it("空文字は空", () => {
    expect(textToVisemes("")).toEqual([]);
  });
});

describe("buildTimeline / timelineDuration(1拍の長さを掛けて並べる)", () => {
  it("1拍ずつ隙間なく並ぶ", () => {
    const t = buildTimeline(["aa", null, "oh"], 0.1);
    expect(t.map((s) => s.viseme)).toEqual(["aa", null, "oh"]);
    expect(t[0]).toMatchObject({ start: 0 });
    expect(t[1].start).toBeCloseTo(t[0].end);
    expect(timelineDuration(t)).toBeCloseTo(0.3);
  });

  it("空の並びの長さは 0", () => {
    expect(timelineDuration([])).toBe(0);
  });
});

describe("sampleTimeline(時刻 t の母音ごとの重み)", () => {
  const t = buildTimeline(["aa", null], 1);

  it("拍の真ん中でいちばん大きく(1)、端では小さい(0.35)", () => {
    expect(sampleTimeline(t, 0.5).aa).toBeCloseTo(1);
    expect(sampleTimeline(t, 0).aa).toBeCloseTo(0.35);
    // 他の母音は 0 のまま
    expect(sampleTimeline(t, 0.5).oh).toBe(0);
  });

  it("口を閉じる拍・並びの外では全部 0", () => {
    const closed = sampleTimeline(t, 1.5);
    expect(Object.values(closed).every((w) => w === 0)).toBe(true);
    const after = sampleTimeline(t, 5);
    expect(Object.values(after).every((w) => w === 0)).toBe(true);
  });
});

describe("fromTriples / fitText(TTS の情報から並びを作る)", () => {
  it("TTS が返した [母音, 開始, 終了] をそのまま使う", () => {
    expect(fromTriples([["ih", 0.2, 0.35]])).toEqual([{ viseme: "ih", start: 0.2, end: 0.35 }]);
  });

  it("母音が分からないときは、文字から推測して音声の長さにちょうど収める", () => {
    const t = fitText("あいう", 0.9);
    expect(t).toHaveLength(3);
    expect(timelineDuration(t)).toBeCloseTo(0.9);
  });

  it("口の形が無い文字や長さ 0 の音声では空", () => {
    expect(fitText("xyz", 1)).toEqual([]);
    expect(fitText("あ", 0)).toEqual([]);
  });
});
