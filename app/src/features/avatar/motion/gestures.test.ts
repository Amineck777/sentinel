// 会話の仕草の表と、出しすぎない門番(GestureGate)のテスト(ADR 0121 PR3)
import { describe, expect, it } from "vitest";
import {
  GESTURE_GAP_SEC,
  GESTURE_NAMES,
  GESTURE_PER_TURN,
  GESTURES,
  GestureGate,
  isGestureName,
  toGestureLevel,
} from "./gestures";
import { IdleLife } from "./idleLife";

const seq = (...values: number[]) => {
  let i = 0;
  return () => values[Math.min(i++, values.length - 1)];
};

describe("仕草の表", () => {
  it("うなずき以外の仕草はすべて表にあり、最後に手を待機ポーズへ戻す", () => {
    for (const name of GESTURE_NAMES) {
      if (name === "nod") continue;
      const steps = GESTURES[name].steps;
      // 時刻は増えていく
      for (let i = 1; i < steps.length; i++) expect(steps[i].t).toBeGreaterThan(steps[i - 1].t);
      // 手を動かす仕草は、終わる前に手を待機ポーズ(null)へ戻している
      const moves = steps.some((s) => s.right || s.left);
      if (moves) expect(steps.some((s) => s.right === null || s.left === null)).toBe(true);
    }
  });

  it("会話の仕草は、話し終えて状態が変わっても最後まで続く(ときどきの仕草とは違う)", () => {
    const life = new IdleLife(seq(0));
    life.update("speaking", 0, 0);
    life.playGesture(GESTURES.present, 0);
    expect(life.update("speaking", 0.5, 0.1).playing).toBe("present");
    expect(life.update("idle", 0.6, 0.1).playing).toBe("present");
    expect(life.update("idle", 10, 0.1).playing).toBeNull();
  });
});

describe("GestureGate(出しすぎない門番)", () => {
  it("1 ターンに 2 回まで。新しいターンで数え直す", () => {
    const g = new GestureGate(seq(0));
    g.level = "high";
    expect(g.allow("bow", "tag", 0)).toBe(true);
    expect(g.allow("present", "tag", 10)).toBe(true);
    expect(GESTURE_PER_TURN).toBe(2);
    expect(g.allow("wave", "tag", 20)).toBe(false);
    g.newTurn();
    expect(g.allow("wave", "tag", 30)).toBe(true);
  });

  it("前の仕草から 4 秒は空ける。同じ仕草は続けない", () => {
    const g = new GestureGate(seq(0));
    g.level = "high";
    expect(g.allow("bow", "tag", 0)).toBe(true);
    expect(g.allow("tilt", "tag", GESTURE_GAP_SEC - 0.1)).toBe(false);
    g.newTurn();
    expect(g.allow("bow", "tag", 10)).toBe(false);
  });

  it("推測から来た仕草は、量の割合で間引く(控えめ = 4 割)。タグは間引かない", () => {
    const pass = new GestureGate(seq(0.3)); // 0.3 < 0.4 → 出す
    expect(pass.allow("bow", "guess", 0)).toBe(true);
    const drop = new GestureGate(seq(0.5)); // 0.5 ≥ 0.4 → 出さない
    expect(drop.allow("bow", "guess", 0)).toBe(false);
    expect(drop.allow("bow", "tag", 0)).toBe(true);
  });

  it("量が「なし」なら出さない。試す(test)はいつも通す", () => {
    const g = new GestureGate(seq(0));
    g.level = "none";
    expect(g.allow("bow", "tag", 0)).toBe(false);
    expect(g.allow("bow", "test", 0)).toBe(true);
    expect(g.allow("bow", "test", 0.1)).toBe(true);
  });
});

describe("名前の読み替え", () => {
  it("知らない仕草の名前は弾き、知らない量は「控えめ」にする", () => {
    expect(isGestureName("bow")).toBe(true);
    expect(isGestureName("dance")).toBe(false);
    expect(toGestureLevel("high")).toBe("high");
    expect(toGestureLevel("???")).toBe("low");
  });
});
