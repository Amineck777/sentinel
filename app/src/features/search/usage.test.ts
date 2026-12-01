import { describe, expect, it } from "vitest";
import { localLine, monthLabel, tavilyLine, usageLevel } from "./usage";

describe("今月の検索の回数", () => {
  it("8 割で注意、上限で超過", () => {
    expect(usageLevel(799, 1000)).toBe("ok");
    expect(usageLevel(800, 1000)).toBe("warn");
    expect(usageLevel(1000, 1000)).toBe("over");
  });

  it("Tavily の数えを残り回数つきで出す", () => {
    const line = tavilyLine({
      used: 152,
      limit: 1000,
      plan: "Researcher",
      key_used: 150,
      key_limit: null,
    });
    expect(line?.text).toBe("152 / 1,000 回(残り 848 回)");
    expect(line?.level).toBe("ok");
    expect(line?.ratio).toBeCloseTo(0.152);
  });

  it("キーに上限を付けていればそちらを使う", () => {
    const line = tavilyLine({ used: 500, limit: 1000, plan: null, key_used: 90, key_limit: 100 });
    expect(line?.text).toBe("90 / 100 回(残り 10 回)");
    expect(line?.level).toBe("warn");
  });

  it("読めないときは出さない", () => {
    expect(tavilyLine(null)).toBeNull();
    expect(
      tavilyLine({ used: null, limit: null, plan: null, key_used: null, key_limit: null }),
    ).toBeNull();
  });

  it("このパソコンの記録を多い順に1行にする", () => {
    expect(localLine({ ddgs: { ok: 3 }, tavily: { ok: 11, error: 1 } })).toBe(
      "Tavily 12 回(うち失敗 1)・DuckDuckGo など 3 回",
    );
    expect(localLine({})).toBe("まだ検索していません");
  });

  it("月の表示", () => {
    expect(monthLabel("2026-12")).toBe("12月");
  });
});
