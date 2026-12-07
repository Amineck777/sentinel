// モーションファイルの名前の対応(clipMap.ts)と、入り・抜けの重み(clips.ts)。ADR 0121 PR5
import { describe, expect, it } from "vitest";
import { parseMapping, resolveMotions } from "./clipMap";
import { CLIP_FADE_IN, CLIP_FADE_OUT, oneShotWeight } from "./clips";

describe("resolveMotions", () => {
  it("ファイル名が仕草名なら使い、名前が合わないものは「使っていない」に出す", () => {
    const plan = resolveMotions(["bow.vrma", "Wave.FBX", "dance.fbx", "idle.vrma"], null);
    expect(plan.use).toEqual({ bow: "bow.vrma", wave: "Wave.FBX", idle: "idle.vrma" });
    expect(plan.unused).toEqual(["dance.fbx"]);
    expect(plan.problems).toEqual([]);
  });

  it("同じ名前の .vrma と .fbx があれば .vrma を使う", () => {
    expect(resolveMotions(["bow.fbx", "bow.vrma"], null).use.bow).toBe("bow.vrma");
  });

  it("motions.yaml の対応がファイル名より優先し、書き間違いは問題として出す", () => {
    const yaml = [
      "# 仕草名: ファイル名",
      "bow: お辞儀.VRMA   # 大文字・小文字は区別しない",
      'wave: "dance.fbx"',
      "jump: dance.fbx",
      "think: missing.vrma",
      "これは書き方が違う",
    ].join("\n");
    const plan = resolveMotions(["お辞儀.vrma", "bow.vrma", "dance.fbx"], yaml);
    expect(plan.use).toEqual({ bow: "お辞儀.vrma", wave: "dance.fbx" });
    expect(plan.unused).toEqual(["bow.vrma"]);
    expect(plan.problems).toHaveLength(3);
    expect(plan.problems.join("\n")).toMatch(/jump/);
    expect(plan.problems.join("\n")).toMatch(/missing\.vrma/);
  });

  it("parseMapping は空行とメモを飛ばす", () => {
    expect(parseMapping("\n  # メモ\nnod: a.vrma\n")).toEqual({
      pairs: [["nod", "a.vrma"]],
      problems: [],
    });
  });
});

describe("oneShotWeight", () => {
  const p = { startedAt: 10, endAt: 13 };
  it("入りで 0 → 1、途中は 1、抜けで 1 → 0", () => {
    expect(oneShotWeight(p, 10)).toBe(0);
    expect(oneShotWeight(p, 10 + CLIP_FADE_IN / 2)).toBeCloseTo(0.5);
    expect(oneShotWeight(p, 11.5)).toBe(1);
    expect(oneShotWeight(p, 13 - CLIP_FADE_OUT / 2)).toBeCloseTo(0.5);
    expect(oneShotWeight(p, 13)).toBe(0);
  });

  it("入りと抜けより短いクリップは、割合で縮めて途中で 1 に届く", () => {
    const short = { startedAt: 0, endAt: 0.35 };
    expect(oneShotWeight(short, 0.15)).toBeCloseTo(1);
  });
});
