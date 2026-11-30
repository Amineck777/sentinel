/**
 * 記憶の窓が使うコアの API(core/sentinel_core/api/http/memory_window.py)。
 *
 * 共通の api()(api/client.ts)は失敗の理由を「404 /path」としか返さない。
 * 記憶の窓では「新しい方の変更から取り消してください」などコアの説明をそのまま見せたいので、
 * ここで応答の detail を読んでエラー文にする。
 */

import type { CoreInfo } from "../../api/client";

/** 記憶の窓で扱う種類。entity = 人物・組織・場所・概念・目標(段階3。まとめて「もの」) */
export type ItemType = "fact" | "episode" | "entity";
export const ENTITY_KINDS = ["person", "org", "place", "concept", "goal"] as const;
export type EntityKind = (typeof ENTITY_KINDS)[number];
export type Origin = "stated" | "extracted" | "inferred" | "confirmed";
export type Status = "active" | "forgotten" | "superseded";

/** しまった記憶か(段階5)。行の status は active のまま、しまった日時だけが入る */
export function isArchived(item: { status: string; archived_at?: string | null }): boolean {
  return item.status === "active" && !!item.archived_at;
}

export type Fact = {
  id: string;
  category: string;
  content: string;
  kind: "fact" | "inference";
  confidence: number;
  importance: number;
  pinned: number;
  expires_at: string | null;
  // いつから正しいか(段階6)。"2020" / "2020-05" / "2020-05-03"。分からなければ null
  valid_from?: string | null;
  // いつまで正しかったか。状況が変わって古い版になった事実だけ(間違いだった版は null)
  valid_to?: string | null;
  source_character_id: string | null;
  status: Status;
  archived_at?: string | null; // しまった日時(段階5)
  superseded_by: string | null;
  created_at: string;
  updated_at: string;
  origin: Origin | null;
};

export type Episode = {
  id: string;
  character_id: string | null;
  started_at: string;
  ended_at: string;
  summary: string;
  importance: number;
  status: Status;
  archived_at?: string | null;
  created_at: string;
  origin: Origin | null;
};

export type Entity = {
  id: string;
  kind: EntityKind;
  label: string;
  aliases: string[];
  origin: Origin;
  confidence: number;
  importance: number;
  status: Status;
  created_at: string;
  updated_at: string;
  degree?: number; // 一覧のときだけ(つながりの数)
};

export type Item = Fact | Episode | Entity;

export type Edge = {
  id: string;
  src: string;
  dst: string;
  type: string;
  origin: Origin;
  confidence: number;
  status: string;
  rationale: string | null;
  src_label: string | null;
  dst_label: string | null;
  src_kind: string | null; // ノードの kind(fact / episode / person など)
  dst_kind: string | null;
  created_at: string;
};

export type Revision = {
  id: string;
  batch_id: string;
  actor: string;
  action: string;
  reason: string | null;
  created_at: string;
  undone_by: string | null;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
};

/** 事実の版の1つ(移り変わり。段階6)。ended = その版が終わった理由 */
export type Version = {
  id: string;
  content: string;
  status: string;
  valid_from: string | null;
  valid_to: string | null;
  created_at: string;
  ended: "changed" | "corrected" | null; // changed = 状況が変わった / corrected = 間違いだった
  current: boolean; // いま詳細で開いている版
};

export type Detail = {
  item: Item & { origin: Origin };
  edges: Edge[];
  history: Revision[];
  versions?: Version[]; // 事実だけ。版が1つなら空
};

export type Change = {
  batch_id: string;
  actor: string;
  reason: string | null;
  created_at: string;
  undone_by: string | null;
  changes: {
    action: string;
    item_type: string;
    item_id: string;
    before: Brief | null;
    after: Brief | null;
  }[];
};

/** 変更の前後の要点(文・状態・固定・重要度・確かさ) */
export type Brief = {
  text: string;
  status: string;
  pinned?: boolean;
  importance?: number;
  origin?: Origin | null;
};

export type PurgePreview = {
  items: { item_type: ItemType; item_id: string; text: string; status: string }[];
  messages: number;
  related: { item_type: ItemType; item_id: string; text: string; status: string }[];
};

export type Problems = {
  turns: {
    id: string;
    character_id: string | null;
    model: string | null;
    started_at: string;
    total_ms: number | null;
    error: string;
  }[];
  memory_jobs: {
    id: string;
    character_id: string | null;
    model: string | null;
    started_at: string;
    error: string | null;
  }[];
};

/** 変更の結果。batch_id を「元に戻す」に使う */
export type Done = { batch_id: string; item_id: string };

export async function call<T>(core: CoreInfo, path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${core.baseUrl}/v1${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      "X-Sentinel-Token": core.token,
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    throw new Error(await errorText(res));
  }
  return res.json() as Promise<T>;
}

/** コアのエラー応答({detail: "..."} か、入力の検査なら {detail: [{msg}]})を1つの文にする */
async function errorText(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) {
      return body.detail
        .map((d: { msg?: string }) => (d.msg ?? "").replace(/^Value error, /, ""))
        .join(" / ");
    }
  } catch {
    // 本文が JSON でない(コアが落ちている等)
  }
  return `コアがエラーを返しました(${res.status})`;
}

export const post = (body?: unknown): RequestInit => ({
  method: "POST",
  body: body === undefined ? undefined : JSON.stringify(body),
});
export const patch = (body: unknown): RequestInit => ({
  method: "PATCH",
  body: JSON.stringify(body),
});

// --- 画面に出す言葉 ---
export const ORIGIN_LABEL: Record<Origin, string> = {
  stated: "本人が言った",
  extracted: "会話から",
  inferred: "推測",
  confirmed: "確認済み",
};

export const CATEGORY_LABEL: Record<string, string> = {
  profile: "プロフィール",
  preference: "好み",
  plan: "予定",
  promise: "約束",
  work: "仕事・学業",
  health: "体調",
  relationship: "人間関係",
  habit: "習慣",
  other: "その他",
};

export const ACTOR_LABEL: Record<string, string> = {
  master: "マスター",
  extractor: "記憶づくり",
  dedup: "重複のまとめ",
  inferrer: "関係の推測",
  organizer: "整理係",
  system: "システム",
};

export const ACTION_LABEL: Record<string, string> = {
  create: "作った",
  revise: "直した(新しい版)",
  reconfirm: "再確認",
  correct: "会話で訂正",
  change: "状況が変わった(新しい版)",
  supersede: "古い版にした",
  forget: "忘れた",
  restore: "思い出した",
  edit: "直した",
  confirm: "確かめた",
  merge: "まとめた",
  link: "つないだ",
  pin: "固定",
  undo: "取り消し",
  reject: "却下した",
  unlink: "線を外した",
  archive: "しまった",
  unarchive: "しまうのをやめた",
};

export const EDGE_LABEL: Record<string, string> = {
  supersedes: "新しい版と古い版のつながり",
  precedes: "時間の順",
  mentions: "触れている(出来事 → 事実・もの、事実 → もの)",
  similar_to: "意味が近い",
  causes: "原因と結果(推測)",
  part_of: "所属(推測)",
  develops_into: "発展(推測)",
  depends_on: "前提(推測)",
  related_to: "関連(推測)",
};

/** AI が推測する関係の種類(段階3。コアの inferrer.RELATION_TYPES と同じ) */
export const INFERRED_TYPES = new Set([
  "causes",
  "part_of",
  "develops_into",
  "depends_on",
  "related_to",
]);

export const STATUS_LABEL: Record<string, string> = {
  active: "使っている",
  forgotten: "忘れた",
  superseded: "古い版",
  archived: "しまった",
};

/** DB の UTC 時刻(2026-11-29T01:00:00Z)を、この PC の時刻で短く */
export function localTime(stamp: string | null | undefined): string {
  if (!stamp) return "";
  const d = new Date(stamp);
  if (Number.isNaN(d.getTime())) return stamp;
  return d.toLocaleString("ja-JP", {
    year: "numeric",
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export const ENTITY_KIND_LABEL: Record<EntityKind, string> = {
  person: "人物",
  org: "組織",
  place: "場所",
  concept: "概念",
  goal: "目標",
};

/** 「いつから」の "2020" / "2020-05" / "2020-05-03" を「2020年」「2020年5月」「2020年5月3日」に */
export function whenText(value: string | null | undefined): string {
  if (!value) return "";
  const units = ["年", "月", "日"];
  return value
    .split("-")
    .slice(0, 3)
    .map((p, i) => `${Number(p)}${units[i]}`)
    .join("");
}

/** 「いつから」の入力が正しい形か(コアの normalize_when と同じ形。今日より後はコアが断る) */
export function isWhen(value: string): boolean {
  return /^\d{4}(-\d{2}(-\d{2})?)?$/.test(value.trim());
}

export function itemText(item: Item): string {
  if ("content" in item) return item.content;
  if ("summary" in item) return item.summary;
  return item.label;
}

/** ノードの kind(グラフ・つながり)から、記憶の窓の種類へ */
export function itemTypeOf(kind: string | null | undefined): ItemType {
  if (kind === "fact" || kind === "episode") return kind;
  return "entity";
}

// --- グラフ(段階2) ---
export type GraphNode = {
  id: string;
  kind: string; // fact / episode / person / org / place / concept / goal
  label: string;
  origin: Origin;
  confidence: number;
  importance: number;
  status: string;
  character_id: string | null;
  valid_from: string | null;
  valid_to: string | null;
  created_at: string;
  updated_at: string;
  category: string | null;
  pinned: number | null;
  degree: number;
  aliases: string[];
  topic_id?: string | null; // 話題のまとまり(段階5)。まだ整理していなければ無い
  // 出来事の種類(疑似感情 PR4)。milestone = 関係の節目。出来事以外は null
  episode_kind?: string | null;
  // 期間で絞る画面用(段階6)。"YYYY-MM-DD"。終わりが null なら今も続いている
  period_from?: string | null;
  period_to?: string | null;
  on_timeline?: boolean; // false = 忘れた・間違いだった古い版など(期間で絞るときに出さない)
};

export type GraphEdge = {
  id: string;
  src: string;
  dst: string;
  type: string;
  weight: number;
  confidence: number;
  origin: Origin;
  status: string;
  rationale: string | null;
};

/** 話題のまとまり(段階5)。整理係が NetworkX で見つけ、LLM が名前を付ける */
export type Topic = {
  id: string;
  label: string;
  size: number;
  color: number | null; // 色の番号(0〜11)。多すぎる話題は null(灰色)
  named_by: "llm" | "fallback" | string;
  updated_at: string;
};

export type GraphData = {
  nodes: GraphNode[];
  edges: GraphEdge[];
  total: number;
  topics?: Topic[];
};

// --- 参照履歴(段階4) ---
/** 返答1回分。query はマスターの発言(思い出す手がかり)、reply はエヴァの返答(短くしたもの) */
export type RecallTurn = {
  id: string;
  session_id: string;
  character_id: string | null;
  model: string | null;
  started_at: string;
  total_ms: number | null;
  error: string | null;
  prompt_version: string | null;
  query_message_id: string | null;
  message_id: string | null;
  query: string | null;
  reply: string | null;
  traced: boolean; // false = 参照履歴を記録する前の返答(入れた記憶の ID だけがある)
  n_items?: number;
  n_related?: number;
};

/** 入れた枠。fixed = 固定枠 / search = 話題の検索 / related = 関係をたどって / unknown = 記録なし */
export type TraceSlot = "fixed" | "search" | "related" | "unknown";

export type TraceItem = {
  position: number;
  item_type: ItemType;
  item_id: string;
  slot: TraceSlot;
  score: number | null;
  seed_id: string | null;
  via_id: string | null;
  edge_type: string | null;
  edge_ids: string[];
  label: string | null; // 完全に削除した記憶は null
  kind: string | null;
  status: string; // active / forgotten / superseded / deleted
  seed_label: string | null;
  via_label: string | null;
};

export type TraceEdge = {
  id: string;
  src: string;
  dst: string;
  type: string;
  origin: Origin;
  confidence: number;
  status: string;
};

export type Trace = {
  turn: RecallTurn;
  items: TraceItem[];
  edges: TraceEdge[];
  nodes: string[]; // グラフで光らせる点(入れた記憶・種・経由した「もの」)
  seeds: string[];
};

export const SLOT_LABEL: Record<TraceSlot, string> = {
  search: "話題から思い出した",
  related: "関係をたどって思い出した",
  fixed: "いつも覚えている(固定枠)",
  unknown: "入れた記憶(理由の記録なし)",
};

/** 関係の短い名前(参照履歴の「どの線を通ったか」) */
export const EDGE_SHORT: Record<string, string> = {
  causes: "原因",
  part_of: "所属",
  develops_into: "発展",
  depends_on: "前提",
  related_to: "関連",
  mentions: "触れている",
  similar_to: "意味が近い",
  precedes: "時間の順",
  supersedes: "版の置き換え",
};

// --- 提案(段階5) ---
/** 提案の組の片方。完全に削除したものは text = null、status = deleted */
export type ProposalItem = {
  id: string;
  text: string | null;
  status: string;
  created_at?: string;
  importance?: number;
  category?: string;
  kind?: string;
  aliases?: string[];
};

/** 見直しの提案の線(段階5の後半。弱く、使われていない AI の推測) */
export type ProposalEdge = {
  id: string;
  type: string;
  origin: Origin;
  confidence: number;
  status: string;
  rationale: string | null;
  created_at: string;
  src: string;
  dst: string;
  src_kind: string | null;
  dst_kind: string | null;
};

export type Proposal = {
  id: string;
  kind: "merge" | "conflict" | "weak_edge";
  item_type: "fact" | "entity" | "edge";
  a_id: string;
  b_id: string;
  status: "pending" | "held" | "approved" | "rejected";
  keep_id: string | null; // AI が「残す方」とした記憶
  reason: string | null;
  distance: number | null;
  model: string | null;
  batch_id: string | null;
  created_at: string;
  decided_at: string | null;
  a: ProposalItem; // 関係の見直しでは、線の元(src)の記憶
  b: ProposalItem; // 線の先(dst)の記憶
  edge?: ProposalEdge | null; // 関係の見直しのときだけ(完全に削除した線は null)
};

export type OrganizeRun = {
  id: string;
  started_at: string;
  finished_at: string | null;
  status: "running" | "done" | "cancelled" | "failed";
  trigger: string | null;
  model: string | null;
  counts: {
    pairs?: number;
    merge?: number;
    conflict?: number;
    archived?: number;
    restored?: number;
    weak_edges?: number;
    topics?: number;
  };
  error: string | null;
};

export const PROPOSAL_STATUS_LABEL: Record<Proposal["status"], string> = {
  pending: "未決",
  held: "保留",
  approved: "承認した",
  rejected: "却下した",
};

export const RUN_STATUS_LABEL: Record<OrganizeRun["status"], string> = {
  running: "整理中",
  done: "済み",
  cancelled: "途中で止めた(話しかけられた)",
  failed: "失敗",
};

// --- 気持ち(疑似感情 PR6。core/sentinel_core/api/http/affect.py) ---
/** 今の状態(GET /v1/affect)。値はどれも 0〜1(PAD だけ −1〜1) */
export type AffectSnapshot = {
  character_id: string;
  at: string;
  hormones: Record<string, { label: string; value: number; set_point: number }>;
  feelings: {
    kind: string;
    label: string;
    target: string | null;
    intensity: number;
    reasons: string[];
  }[];
  memo: string;
  allostasis: { cortisol: number };
  mood: {
    waves: { bands: Record<string, number>; dominant: string; label: string; speed: number };
    idle_minutes: number | null;
  };
};

/** 判定1件の状態。undone = 取り消した(元に戻せる)、reset = 初期化した(戻せない) */
export type JudgementStatus = "active" | "undone" | "reset";

export type FeelingRow = {
  id: string;
  kind: string;
  label: string;
  at: string;
  intensity: number; // 生まれたときの強さ
  now: number; // 今の強さ(取り消した・初期化したものは 0)
  target: string | null;
  reason: string;
  source: string; // rule:名前 / tag:タグ / extract / manual
  status: JudgementStatus;
  episode_id: string | null;
};

export type RelationRow = {
  id: string;
  at: string;
  d_trust: number;
  d_closeness: number;
  trust: number; // 変化後の値
  closeness: number;
  reason: string;
  source: string; // extract / rule:first_of_day / reset
  milestone: string | null;
  episode_id: string | null;
  status: JudgementStatus;
};

/** 線と履歴(GET /v1/affect/history) */
export type AffectHistory = {
  character_id: string;
  at: string;
  curves: {
    at: string[];
    step_min: number;
    hormones: Record<string, (number | null)[]>;
    labels: Record<string, string>;
    set_points: Record<string, number>;
  };
  feelings: FeelingRow[];
  relationship: {
    trust: number;
    closeness: number;
    init: { trust: number; closeness: number };
    events: RelationRow[];
  };
};
