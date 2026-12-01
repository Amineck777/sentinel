/**
 * 今月の検索の回数(歯車の「調べもの」に出す)。Tavily の無料枠(月 1,000 回)を超えないように見るためのもの。
 * コアの GET /v1/search/usage の形と、画面に出す文の組み立て(テストしやすいよう画面から分けた)。
 */

/** エンジンごと・結果ごとの回数。{"tavily": {"ok": 12, "error": 1}} */
export type LocalCounts = Record<string, Record<string, number>>;

export type TavilyUsage = {
  used: number | null; // アカウント(プラン)全体で、今の請求期間に使った回数
  limit: number | null; // プランの上限(無料なら 1,000)
  plan: string | null;
  key_used: number | null; // このキーだけで使った回数
  key_limit: number | null; // キーに付けた上限(付けていなければ null)
};

export type SearchUsage = {
  month: string; // "2026-12"(このパソコンの時刻での今月)
  local: LocalCounts;
  tavily: TavilyUsage | null;
  tavily_error: string | null;
};

/** 上限に近いかどうか。8 割を超えたら注意、上限に達したら超過 */
export type UsageLevel = "ok" | "warn" | "over";

/** 8 割を超えたら色を変えて知らせる(残り 200 回を切ったあたりで気付けるように) */
export const WARN_RATIO = 0.8;

export function usageLevel(used: number, limit: number): UsageLevel {
  if (limit <= 0) return "ok";
  if (used >= limit) return "over";
  return used / limit >= WARN_RATIO ? "warn" : "ok";
}

/** Tavily の数えを1行にする。読めなければ null(画面は「このパソコンの記録」だけを出す) */
export function tavilyLine(
  t: TavilyUsage | null,
): { text: string; ratio: number | null; level: UsageLevel } | null {
  if (!t) return null;
  // キーに上限を付けていればそちらが先に効くので優先する。無ければプラン全体
  const used = t.key_limit != null ? t.key_used : t.used;
  const limit = t.key_limit ?? t.limit;
  if (used == null) return null;
  if (limit == null || limit <= 0) {
    return { text: `${used.toLocaleString()} 回`, ratio: null, level: "ok" };
  }
  const left = Math.max(limit - used, 0);
  return {
    text: `${used.toLocaleString()} / ${limit.toLocaleString()} 回(残り ${left.toLocaleString()} 回)`,
    ratio: Math.min(used / limit, 1),
    level: usageLevel(used, limit),
  };
}

const ENGINE_NAMES: Record<string, string> = { tavily: "Tavily", ddgs: "DuckDuckGo など" };

/** このパソコンの記録を1行にする。例: 「Tavily 12 回(うち失敗 1)・DuckDuckGo など 30 回」 */
export function localLine(local: LocalCounts): string {
  const parts = Object.entries(local)
    .map(([engine, byStatus]) => {
      const total = Object.values(byStatus).reduce((a, b) => a + b, 0);
      const failed = byStatus.error ?? 0;
      const name = ENGINE_NAMES[engine] ?? engine;
      return { name, total, text: `${name} ${total} 回${failed ? `(うち失敗 ${failed})` : ""}` };
    })
    .filter((p) => p.total > 0)
    .sort((a, b) => b.total - a.total);
  return parts.length ? parts.map((p) => p.text).join("・") : "まだ検索していません";
}

/** "2026-12" → "12月" */
export function monthLabel(month: string): string {
  const m = Number(month.split("-")[1]);
  return Number.isFinite(m) && m > 0 ? `${m}月` : month;
}
