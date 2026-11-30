// 記憶のグラフの形と見た目(graphModel.ts)のテスト。点と線の色・太さ・向き、まわりの点の集め方を確かめる。
import { describe, expect, it } from "vitest";
import {
  CONFIRMED_REASONED_COLOR,
  INACTIVE_COLOR,
  INFERRED_COLOR,
  KIND_COLOR,
  MILESTONE_COLOR,
  NO_TOPIC_COLOR,
  TOPIC_COLORS,
  buildGraph,
  neighborhood,
  nodeColor,
  topicColor,
} from "./graphModel";
import type { GraphData, GraphEdge, GraphNode } from "./memoryApi";

/** テスト用の点。見た目に関係する項目だけ変える */
function node(id: string, extra: Partial<GraphNode> = {}): GraphNode {
  return {
    id,
    kind: "fact",
    label: id,
    origin: "stated",
    confidence: 1,
    importance: 0.5,
    status: "active",
    character_id: null,
    valid_from: null,
    valid_to: null,
    created_at: "2026-11-30T00:00:00Z",
    updated_at: "2026-11-30T00:00:00Z",
    category: null,
    pinned: null,
    degree: 0,
    aliases: [],
    ...extra,
  };
}

/** テスト用の線 */
function edge(id: string, src: string, dst: string, extra: Partial<GraphEdge> = {}): GraphEdge {
  return {
    id,
    src,
    dst,
    type: "mentions",
    weight: 1,
    confidence: 1,
    origin: "extracted",
    status: "active",
    rationale: null,
    ...extra,
  };
}

describe("nodeColor(点の色)", () => {
  it("種類ごとの色", () => {
    expect(nodeColor({ kind: "person", status: "active", origin: "stated" })).toBe(
      KIND_COLOR.person,
    );
  });

  it("忘れた・古い版は灰色が最優先。次に推測は琥珀色、関係の節目は白", () => {
    expect(nodeColor({ kind: "fact", status: "forgotten", origin: "inferred" })).toBe(
      INACTIVE_COLOR,
    );
    expect(nodeColor({ kind: "fact", status: "active", origin: "inferred" })).toBe(INFERRED_COLOR);
    expect(
      nodeColor({
        kind: "episode",
        status: "active",
        origin: "extracted",
        episode_kind: "milestone",
      }),
    ).toBe(MILESTONE_COLOR);
  });

  it("知らない種類は既定の灰青", () => {
    expect(nodeColor({ kind: "unknown", status: "active", origin: "stated" })).toBe("#7c8b99");
  });
});

describe("topicColor(話題の色)", () => {
  it("番号の色。12色を超えたら先頭から回す。番号が無ければ灰色", () => {
    expect(topicColor(0)).toBe(TOPIC_COLORS[0]);
    expect(topicColor(TOPIC_COLORS.length)).toBe(TOPIC_COLORS[0]);
    expect(topicColor(null)).toBe(NO_TOPIC_COLOR);
    expect(topicColor(undefined)).toBe(NO_TOPIC_COLOR);
  });
});

describe("buildGraph(コアの点と線 → graphology のグラフ)", () => {
  const data: GraphData = {
    nodes: [
      node("a", { importance: 1, degree: 4, aliases: ["別名A"], label: "あ".repeat(50) }),
      node("b"),
      node("c"),
    ],
    edges: [
      edge("e1", "a", "b"), // 触れている(向きあり)
      edge("e2", "b", "c", { type: "similar_to", confidence: 0.5 }), // 意味が近い(向きなし)
      edge("e3", "a", "c", { type: "causes", origin: "confirmed" }), // 推測を確かめたもの
      edge("e4", "a", "zzz"), // 相手の点が無い線は捨てる
    ],
    total: 3,
  };
  const g = buildGraph(data);

  it("点と、両端のそろった線だけが入る", () => {
    expect(g.order).toBe(3);
    expect(g.size).toBe(3);
    expect(g.hasEdge("e4")).toBe(false);
  });

  it("点の大きさは重要度とつながりの数で大きくなる。長い名前は 40 文字で切り、検索用に全文と別名を残す", () => {
    expect(g.getNodeAttribute("a", "size")).toBeGreaterThan(g.getNodeAttribute("b", "size"));
    expect(g.getNodeAttribute("a", "label")).toHaveLength(40);
    expect(g.getNodeAttribute("a", "text")).toContain("別名A");
  });

  it("向きのある関係は矢印、意味が近いは線。意味が近いは確かさで太さが変わる", () => {
    expect(g.getEdgeAttribute("e1", "type")).toBe("arrow");
    expect(g.getEdgeAttribute("e2", "type")).toBe("line");
    expect(g.getEdgeAttribute("e2", "size")).toBeCloseTo(1.25);
  });

  it("推測の関係は「AI の推測」にまとめ、確かめたものは明るく太く描く", () => {
    expect(g.getEdgeAttribute("e3", "relation")).toBe("reasoned");
    expect(g.getEdgeAttribute("e3", "color")).toBe(CONFIRMED_REASONED_COLOR);
    expect(g.getEdgeAttribute("e3", "size")).toBe(1.8);
  });
});

describe("neighborhood(まわりの点)", () => {
  // a → b → c → d の一本道
  const g = buildGraph({
    nodes: ["a", "b", "c", "d"].map((id) => node(id)),
    edges: [edge("1", "a", "b"), edge("2", "b", "c"), edge("3", "c", "d")],
    total: 4,
  });

  it("線の向きに関係なく、指定した段数までたどる", () => {
    expect(neighborhood(g, "c", 1)).toEqual(new Set(["b", "c", "d"]));
    expect(neighborhood(g, "a", 2)).toEqual(new Set(["a", "b", "c"]));
  });

  it("pass が false を返す線の先へは進まない(絞り込みで隠したもの)", () => {
    expect(neighborhood(g, "a", 3, (_edge, other) => other !== "c")).toEqual(new Set(["a", "b"]));
  });
});
