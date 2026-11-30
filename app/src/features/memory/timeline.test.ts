// 期間で絞る(timeline.ts)のテスト。帯の区切り方と、期間に「本当だった」記憶の選び方を確かめる。
import { describe, expect, it } from "vitest";
import type { GraphNode } from "./memoryApi";
import { buildBins, nodesInPeriod, todayKey } from "./timeline";

/** テスト用の点。期間に関係する項目だけ指定し、残りは型を満たす仮の値 */
function node(
  id: string,
  period_from: string | null,
  period_to: string | null = null,
  kind = "fact",
  on_timeline = true,
): GraphNode {
  return { id, kind, period_from, period_to, on_timeline } as unknown as GraphNode;
}

describe("todayKey", () => {
  it("この PC の日付を YYYY-MM-DD(ゼロ埋め)で返す", () => {
    expect(todayKey(new Date(2027, 0, 5))).toBe("2027-01-05");
  });
});

describe("buildBins(帯の区切り)", () => {
  it("いちばん古い始まりの月から今日の月まで、月ごとに区切って数える", () => {
    const bins = buildBins(
      [node("a", "2026-11-03"), node("b", "2026-11-20"), node("c", "2027-01-10")],
      "2027-01-31",
    );
    expect(bins.map((b) => b.key)).toEqual(["2026-11", "2026-12", "2027-01"]);
    expect(bins.map((b) => b.count)).toEqual([2, 0, 1]);
    // 12月の次は翌年の1月(年をまたぐ区切り)
    expect(bins[1]).toMatchObject({ start: "2026-12-01", end: "2027-01-01", label: "2026年12月" });
  });

  it("10年(120か月)を超えると年ごとに区切る", () => {
    const bins = buildBins([node("a", "2015-06-01")], "2026-11-30");
    expect(bins[0]).toMatchObject({ key: "2015", start: "2015-01-01", end: "2016-01-01" });
    expect(bins[bins.length - 1].key).toBe("2026");
  });

  it("年表に載らない点・始まりの無い点は数えない。1つも無ければ空", () => {
    expect(buildBins([node("a", null), node("b", "2026-11-01", null, "fact", false)])).toEqual([]);
  });
});

describe("nodesInPeriod(期間に本当だった点)", () => {
  const from = "2026-12-01";
  const to = "2027-01-01";

  it("始まりが期間の終わりより前で、終わりが無い(今も続く)点は入る", () => {
    expect(nodesInPeriod([node("a", "2026-10-01")], from, to)).toEqual(new Set(["a"]));
  });

  it("期間の後に始まった点は入らない", () => {
    expect(nodesInPeriod([node("a", "2027-01-01")], from, to).size).toBe(0);
  });

  it("状況が変わった日ちょうどから始まる期間には、古い版は入らない", () => {
    expect(nodesInPeriod([node("old", "2026-01-01", "2026-12-01")], from, to).size).toBe(0);
  });

  it("出来事は終わりの日もその日のうちとして扱う(期間の初日に終わった出来事は入る)", () => {
    const ep = node("ep", "2026-12-01", "2026-12-01", "episode");
    expect(nodesInPeriod([ep], from, to)).toEqual(new Set(["ep"]));
  });
});
