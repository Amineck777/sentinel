/**
 * 期間で絞る(記憶のグラフ 段階6「時間」)。グラフの点の「いつからいつまで」から、
 * 帯(月ごと・年ごとの区切り)を作り、選んだ期間に「本当だった」記憶だけを残す。
 *
 * コアが点ごとに period_from / period_to("YYYY-MM-DD")と on_timeline を渡す
 * (memory/graph/dates.py の _period)。ここでは日付の文字列をそのまま比べる
 * ("YYYY-MM-DD" は文字の順 = 日付の順なので、Date にしなくてよい)。
 */

import type { GraphNode } from "./memoryApi";

/** 帯の1区切り。start 以上 end 未満の日付が入る */
export type Bin = { key: string; label: string; start: string; end: string; count: number };

/** 月ごとの区切りにする最大の数(10年分。これより長い期間は年ごと。帯が細くなりすぎないように) */
const MAX_MONTH_BINS = 120;

const pad = (n: number) => String(n).padStart(2, "0");

/** 今日(この PC の日付)を "YYYY-MM-DD" で */
export function todayKey(now: Date = new Date()): string {
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/**
 * 点の始まりの日付から、帯の区切りを作る。いちばん古い始まりから今日まで。
 * count は、その区切りに始まった記憶の数(会話が多かった時期ほど高い棒になる)。
 */
export function buildBins(nodes: GraphNode[], today: string = todayKey()): Bin[] {
  const starts = nodes
    .filter((n) => n.on_timeline && n.period_from)
    .map((n) => n.period_from as string);
  if (starts.length === 0) return [];
  const first = starts.reduce((a, b) => (a < b ? a : b));
  const [fy, fm] = [Number(first.slice(0, 4)), Number(first.slice(5, 7))];
  const [ty, tm] = [Number(today.slice(0, 4)), Number(today.slice(5, 7))];
  const months = (ty - fy) * 12 + (tm - fm) + 1;
  const bins: Bin[] = [];
  if (months <= MAX_MONTH_BINS) {
    for (let i = 0; i < Math.max(1, months); i++) {
      const y = fy + Math.floor((fm - 1 + i) / 12);
      const m = ((fm - 1 + i) % 12) + 1;
      const ny = m === 12 ? y + 1 : y;
      const nm = m === 12 ? 1 : m + 1;
      bins.push({
        key: `${y}-${pad(m)}`,
        label: `${y}年${m}月`,
        start: `${y}-${pad(m)}-01`,
        end: `${ny}-${pad(nm)}-01`,
        count: 0,
      });
    }
  } else {
    for (let y = fy; y <= ty; y++) {
      bins.push({
        key: `${y}`,
        label: `${y}年`,
        start: `${y}-01-01`,
        end: `${y + 1}-01-01`,
        count: 0,
      });
    }
  }
  for (const s of starts) {
    const bin = bins.find((b) => s >= b.start && s < b.end) ?? bins[bins.length - 1];
    if (bin) bin.count += 1;
  }
  return bins;
}

/**
 * 期間 [from, to)(to は次の区切りの初日)に「本当だった」点の ID。
 *
 * 始まりが期間の終わりより前で、終わり(状況が変わった日・予定の期限・会話の終わり)が
 * 期間の始まりより後なら入る。終わりが無い(今も続いている)なら、始まりだけを見る。
 * 状況が変わった日ちょうどから始まる期間には、古い版は入らない(新しい版だけが入る)。
 */
export function nodesInPeriod(nodes: GraphNode[], from: string, to: string): Set<string> {
  const out = new Set<string>();
  for (const n of nodes) {
    if (!n.on_timeline || !n.period_from) continue;
    if (n.period_from >= to) continue;
    // 出来事は同じ日に始まって終わる。終わりの日もその日のうち(>=)とする
    const end = n.period_to;
    if (end && (n.kind === "episode" ? end < from : end <= from)) continue;
    out.add(n.id);
  }
  return out;
}
