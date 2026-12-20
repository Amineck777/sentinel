/**
 * 入力欄の「前に送った文を呼び戻す」(ADR 0126 PR4。↑ / ↓)。
 * 送った文を新しい順に覚え、↑ で1つ古いもの、↓ で1つ新しいものへ。いちばん新しいより先は空の入力欄に戻る。
 * 覚えるのはこの窓を開いている間だけ(保存しない。会話は記憶が持っている)。
 */

/** 覚えておく数 */
export const HISTORY_MAX = 50;

/** 送った文を足す(同じ文が続くときは1つにする) */
export function pushHistory(history: string[], text: string): string[] {
  const t = text.trim();
  if (!t) return history;
  if (history[0] === t) return history;
  return [t, ...history].slice(0, HISTORY_MAX);
}

/**
 * ↑・↓ を押したあとの位置と、入力欄に入れる文。
 * index は「いま何番目を見ているか」(-1 = 呼び戻していない)。動けなければ null
 */
export function stepHistory(
  history: string[],
  index: number,
  dir: "up" | "down",
): { index: number; text: string } | null {
  const next = dir === "up" ? index + 1 : index - 1;
  if (next >= history.length) return null; // いちばん古いより先は無い
  if (next < -1) return null;
  return { index: next, text: next === -1 ? "" : history[next] };
}
