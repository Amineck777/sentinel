/**
 * 記憶のグラフの形と見た目(Sigma.js に渡す前の、描き方に関係ない部分)。
 *
 * - 点(ノード)の色 = 種類(事実・出来事・人物・組織・場所・概念・目標)。推測は琥珀色、
 *   忘れた・古い版は灰色
 * - 点の大きさ = 重要度 + つながりの数
 * - 線(エッジ)の色 = 関係の種類。意味が近い線は、近いほど濃い
 */

import Graph from "graphology";
import type { GraphData, GraphNode } from "./memoryApi";

export type NodeAttrs = {
  x: number;
  y: number;
  size: number;
  color: string;
  label: string;
  text: string; // 全文と別名(検索用。label は長いと短くする)
  kind: string;
  status: string;
  origin: string;
  highlighted?: boolean; // つかんで動かしている点
};
export type EdgeAttrs = { size: number; color: string; type: string; relation: string };

export const KIND_COLOR: Record<string, string> = {
  fact: "#4cc2cf",
  episode: "#a58fd8",
  // もの(段階3)。暗い背景で、事実・出来事とも互いとも見分けやすい色
  person: "#f48fb1",
  org: "#81c784",
  place: "#64b5f6",
  concept: "#ff8a65",
  goal: "#fff176",
};
export const INFERRED_COLOR = "#d9a03f";
export const INACTIVE_COLOR = "#4a5866";

export const RELATION_COLOR: Record<string, string> = {
  supersedes: "#8a97a3",
  precedes: "#5d6f80",
  mentions: "#3f6275",
  similar_to: "#2f8f9a",
};

/** 一覧と同じ名前(凡例と絞り込みに使う) */
export const KIND_NAME: Record<string, string> = {
  fact: "事実",
  episode: "出来事",
  person: "人物",
  org: "組織",
  place: "場所",
  concept: "概念",
  goal: "目標",
};
export const RELATION_NAME: Record<string, string> = {
  supersedes: "版の置き換え",
  precedes: "時間の順",
  mentions: "触れている",
  similar_to: "意味が近い",
};

/** 向きのある関係は矢印で描く(意味が近いは向きが無い) */
const DIRECTED = new Set(["supersedes", "precedes", "mentions"]);

export function nodeColor(n: Pick<GraphNode, "kind" | "status" | "origin">): string {
  if (n.status !== "active") return INACTIVE_COLOR;
  if (n.origin === "inferred") return INFERRED_COLOR;
  return KIND_COLOR[n.kind] ?? "#7c8b99";
}

/** コアの点と線から graphology のグラフを作る。位置は円の上に散らし、あとで力学で整える */
export function buildGraph(data: GraphData): Graph<NodeAttrs, EdgeAttrs> {
  const g = new Graph<NodeAttrs, EdgeAttrs>({ type: "directed", multi: true });
  const n = data.nodes.length || 1;
  data.nodes.forEach((node, i) => {
    // 円周上に等間隔 + 少しのゆらぎ(全部同じ位置だと力学の計算が始まらない)
    const angle = (2 * Math.PI * i) / n;
    const r = 10 + (i % 7);
    g.addNode(node.id, {
      x: Math.cos(angle) * r,
      y: Math.sin(angle) * r,
      size: 3 + node.importance * 6 + Math.sqrt(node.degree) * 1.5,
      color: nodeColor(node),
      label: node.label.length > 40 ? node.label.slice(0, 39) + "…" : node.label,
      text: [node.label, ...(node.aliases ?? [])].join(" "),
      kind: node.kind,
      status: node.status,
      origin: node.origin,
    });
  });
  for (const e of data.edges) {
    if (!g.hasNode(e.src) || !g.hasNode(e.dst)) continue;
    const base = RELATION_COLOR[e.type] ?? "#3a4855";
    g.addEdgeWithKey(e.id, e.src, e.dst, {
      // 意味が近い線は、確かさ(1 - 距離)が高いほど太く
      size: e.type === "similar_to" ? 0.5 + e.confidence * 1.5 : 1,
      color: base,
      type: DIRECTED.has(e.type) ? "arrow" : "line",
      relation: e.type,
    });
  }
  return g;
}

/**
 * start から depth 段までにある点(向きは問わない)。局所グラフに使う。
 * pass が false を返す線と点は、たどらない(絞り込みで隠したもの)
 */
export function neighborhood(
  g: Graph<NodeAttrs, EdgeAttrs>,
  start: string,
  depth: number,
  pass: (edge: string, other: string) => boolean = () => true,
): Set<string> {
  const seen = new Set<string>([start]);
  let frontier = [start];
  for (let d = 0; d < depth; d++) {
    const next: string[] = [];
    for (const id of frontier) {
      g.forEachEdge(id, (edge, _attrs, src, dst) => {
        const other = src === id ? dst : src;
        if (!seen.has(other) && pass(edge, other)) {
          seen.add(other);
          next.push(other);
        }
      });
    }
    frontier = next;
  }
  return seen;
}
