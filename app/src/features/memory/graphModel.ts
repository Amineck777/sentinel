/**
 * 記憶のグラフの形と見た目(Sigma.js に渡す前の、描き方に関係ない部分)。
 *
 * - 点(ノード)の色 = 種類(事実・出来事・人物・組織・場所・概念・目標)。推測は琥珀色、
 *   忘れた・古い版は灰色。関係の節目の出来事(疑似感情 PR4 で付く)は白く光らせる
 * - 点の大きさ = 重要度 + つながりの数
 * - 線(エッジ)の色 = 関係の種類。意味が近い線は、近いほど濃い
 * - AI が推測した関係(原因・発展など)は琥珀色。確かめる前は細く暗く、確かめると太く明るい
 */

import Graph from "graphology";
import { INFERRED_TYPES, type GraphData, type GraphNode } from "./memoryApi";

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
  topic: string | null; // 話題のまとまり(段階5)
  episodeKind: string | null; // 出来事の種類(milestone = 関係の節目)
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
/** AI の推測の点。theme/tokens.css の --warn と同じ値(sigma は CSS を読めないので値で持つ) */
export const INFERRED_COLOR = "#e8ae52";
/** 関係の節目の出来事(「初めて進路の相談をされた」など)。ふつうの出来事(紫)の中で目立つ白 */
export const MILESTONE_COLOR = "#f4f1ff"; // tokens.css の --milestone と同じ値

/**
 * 話題のまとまりの色(段階5)。コアが話題ごとに番号(0〜11)を決め、前回と同じ話題は同じ番号のまま。
 * 暗い背景で互いに見分けやすい12色。番号の無い話題・どの話題にも入らない点は灰色
 */
export const TOPIC_COLORS = [
  "#4cc2cf",
  "#f48fb1",
  "#81c784",
  "#ffb74d",
  "#9fa8ff",
  "#e57373",
  "#fff176",
  "#4db6ac",
  "#ce93d8",
  "#a1887f",
  "#90caf9",
  "#c5e1a5",
];
export const NO_TOPIC_COLOR = "#5b6b7a";

export function topicColor(color: number | null | undefined): string {
  return color === null || color === undefined
    ? NO_TOPIC_COLOR
    : (TOPIC_COLORS[color % TOPIC_COLORS.length] ?? NO_TOPIC_COLOR);
}
export const INACTIVE_COLOR = "#4a5866";

export const RELATION_COLOR: Record<string, string> = {
  supersedes: "#8a97a3",
  precedes: "#5d6f80",
  mentions: "#3f6275",
  similar_to: "#2f8f9a",
  reasoned: "#a07a35", // AI の推測(まだ確かめていない)
};
/** 推測の関係を「合っている」と確かめたあとの色 */
export const CONFIRMED_REASONED_COLOR = "#e8b44c";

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
  reasoned: "AI の推測",
};

/** 向きのある関係は矢印で描く(意味が近いは向きが無い) */
const DIRECTED = new Set([
  "supersedes",
  "precedes",
  "mentions",
  "causes",
  "part_of",
  "develops_into",
  "depends_on",
]);

export function nodeColor(
  n: Pick<GraphNode, "kind" | "status" | "origin"> & { episode_kind?: string | null },
): string {
  if (n.status !== "active") return INACTIVE_COLOR;
  if (n.origin === "inferred") return INFERRED_COLOR;
  if (n.episode_kind === "milestone") return MILESTONE_COLOR;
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
      topic: node.topic_id ?? null,
      episodeKind: node.episode_kind ?? null,
    });
  });
  for (const e of data.edges) {
    if (!g.hasNode(e.src) || !g.hasNode(e.dst)) continue;
    // 推測の関係(原因・発展など)は、凡例と絞り込みでは「AI の推測」の1つにまとめる
    const relation = INFERRED_TYPES.has(e.type) ? "reasoned" : e.type;
    const confirmed = relation === "reasoned" && e.origin === "confirmed";
    g.addEdgeWithKey(e.id, e.src, e.dst, {
      // 意味が近い線は、確かさ(1 - 距離)が高いほど太く。推測は確かめたら太く
      size:
        e.type === "similar_to"
          ? 0.5 + e.confidence * 1.5
          : confirmed
            ? 1.8
            : relation === "reasoned"
              ? 0.8
              : 1,
      color: confirmed ? CONFIRMED_REASONED_COLOR : (RELATION_COLOR[relation] ?? "#3a4855"),
      type: DIRECTED.has(e.type) ? "arrow" : "line",
      relation,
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
