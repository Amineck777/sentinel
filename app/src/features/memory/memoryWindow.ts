/**
 * 記憶の窓のタブと、一覧の並べ替えの決まり(記憶まわりの調整 設計書 v0.1 の段5)。
 *
 * 画面(tsx)から決まりだけを分けて、テストで確かめられるようにしている。
 */
import type { Item, ItemType } from "./memoryApi";

// --- タブ ---

/**
 * 使う目的ごとの5つ。並びがそのまま Ctrl+1〜5 になる。
 * - memory: 記憶そのもの(一覧とグラフ)
 * - knowledge: 手元の資料(メモやマニュアル)。マスターについての記憶とは混ぜないので別にする
 * - inbox: マスターが決めること(整理の提案・人格の手直し・学習データの候補)
 * - inner: キャラの内面(気持ち・夜の振り返り・申し送り)。見るだけ
 * - logs: 仕組みの記録(参照履歴・変更の記録・不具合の記録)。ふだんは見ないので右端に置く
 */
export const MEMORY_TABS = ["memory", "knowledge", "inbox", "inner", "logs"] as const;
export type MemoryTab = (typeof MEMORY_TABS)[number];

/** タブに出す名前。内面のタブはキャラの名前を付ける(汎用モードなら「キャラの様子」) */
export function memoryTabLabel(tab: MemoryTab, characterName: string | null): string {
  switch (tab) {
    case "memory":
      return "記憶";
    case "knowledge":
      return "知識";
    case "inbox":
      return "確認待ち";
    case "inner":
      return `${characterName?.trim() || "キャラ"}の様子`;
    case "logs":
      return "記録";
  }
}

// --- 一覧の並べ替え ---

/** 並べ替える項目。コアの memory/graph/views.py の SORTS と同じ名前 */
export type SortKey = "created" | "updated" | "valid_from" | "importance" | "category" | "name";
export type SortOrder = "desc" | "asc";
export type Sort = { key: SortKey; order: SortOrder };

type SortOption = {
  key: SortKey;
  label: string;
  /** 向きのボタンに出す言葉。[降順, 昇順]。項目ごとに「何が先か」が分かる言い方にする */
  words: [string, string];
  /** この項目を選んだときの最初の向き */
  first: SortOrder;
};

const DATE: [string, string] = ["新しい順", "古い順"];

/** 種類ごとに選べる項目。先頭が既定 */
export const SORT_OPTIONS: Record<ItemType, readonly SortOption[]> = {
  fact: [
    { key: "created", label: "覚えた日", words: DATE, first: "desc" },
    { key: "updated", label: "直した日", words: DATE, first: "desc" },
    { key: "valid_from", label: "いつから", words: DATE, first: "desc" },
    { key: "importance", label: "重要度", words: ["高い順", "低い順"], first: "desc" },
    { key: "category", label: "分類", words: ["逆の順", "分類の順"], first: "asc" },
  ],
  episode: [
    { key: "created", label: "起きた日", words: DATE, first: "desc" },
    { key: "importance", label: "重要度", words: ["高い順", "低い順"], first: "desc" },
  ],
  entity: [
    { key: "importance", label: "話に出た回数", words: ["多い順", "少ない順"], first: "desc" },
    { key: "created", label: "初めて出た日", words: DATE, first: "desc" },
    { key: "updated", label: "最近出た日", words: DATE, first: "desc" },
    { key: "name", label: "名前", words: ["逆の順", "名前の順"], first: "asc" },
  ],
};

export function sortOption(type: ItemType, key: SortKey): SortOption {
  return SORT_OPTIONS[type].find((o) => o.key === key) ?? SORT_OPTIONS[type][0]!;
}

/** 項目を選んだときの並べ方(向きは、その項目で自然な方から始める) */
export function pickSort(type: ItemType, key: SortKey): Sort {
  const option = sortOption(type, key);
  return { key: option.key, order: option.first };
}

/** 向きのボタンに出す言葉(「新しい順」など) */
export function orderWord(type: ItemType, sort: Sort): string {
  return sortOption(type, sort.key).words[sort.order === "desc" ? 0 : 1];
}

/** 一覧の行に出す日付。並べ替えに使っている日付を出す(並びと行の日付が食い違って見えないように) */
export function rowDate(item: Item, sort: Sort): string {
  if ("ended_at" in item) return item.ended_at;
  if (sort.key === "updated") return item.updated_at;
  return item.created_at;
}

/** 行の日付は短く: 今年なら「12/21」、違う年なら「2025/12/21」。時刻は詳細で見る */
export function shortDate(stamp: string, now: Date = new Date()): string {
  const d = new Date(stamp);
  if (Number.isNaN(d.getTime())) return stamp;
  const md = `${d.getMonth() + 1}/${d.getDate()}`;
  return d.getFullYear() === now.getFullYear() ? md : `${d.getFullYear()}/${md}`;
}

/** 種類ごとの並べ方を覚えておく場所(この PC の見た目の好みなので、設定ファイルには入れない) */
const STORAGE_KEY = "sentinel.memory.sort";
export type Sorts = Record<ItemType, Sort>;

export function defaultSorts(): Sorts {
  return {
    fact: pickSort("fact", SORT_OPTIONS.fact[0]!.key),
    episode: pickSort("episode", SORT_OPTIONS.episode[0]!.key),
    entity: pickSort("entity", SORT_OPTIONS.entity[0]!.key),
  };
}

/** 保存した文字列を並べ方に直す。壊れている・知らない項目(古い版の名前など)は既定に戻す */
export function parseSorts(text: string | null): Sorts {
  const sorts = defaultSorts();
  let saved: unknown;
  try {
    saved = JSON.parse(text ?? "null");
  } catch {
    return sorts;
  }
  if (!saved || typeof saved !== "object") return sorts;
  for (const type of Object.keys(sorts) as ItemType[]) {
    const s = (saved as Record<string, Partial<Sort> | null>)[type];
    if (!s || !SORT_OPTIONS[type].some((o) => o.key === s.key)) continue;
    if (s.order === "asc" || s.order === "desc") sorts[type] = { key: s.key!, order: s.order };
  }
  return sorts;
}

export function loadSorts(): Sorts {
  try {
    return parseSorts(localStorage.getItem(STORAGE_KEY));
  } catch {
    return defaultSorts(); // localStorage が使えない環境でも一覧は出す
  }
}

export function saveSorts(sorts: Sorts): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(sorts));
  } catch {
    // 保存できなくても困らない(次に開いたとき既定の並びになるだけ)
  }
}
