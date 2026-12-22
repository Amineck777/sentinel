/**
 * 夜の振り返り(ADR 0129)の画面まわりの型と小さな計算。
 * コアの /v1/reflection(core/sentinel_core/api/http/reflection.py)の形に合わせる。
 * 記憶の窓(「〇〇の様子」と「確認待ち」)と、歯車「夜の振り返り」の両方から使う。
 */

export type StepName = "read" | "memory" | "measure" | "fix" | "lora" | "diary";

export type RunStep = { name: StepName; label: string; result: string | null };

export type Drift = { kind: string; reason: string };

export type RunStats = {
  read?: { user_messages?: number; replies?: number; recent_replies?: number };
  measure?: {
    rules?: { checked: number; violations: Record<string, number> };
    judge?: { checked: number; avg: number | null; low: Record<string, number> };
    probe?: {
      rate: number | null;
      cases: number;
      passed: number;
      axes: Record<string, number>;
    } | null;
    probe_avg7?: number | null;
    drift?: Drift[];
  };
  fix?: {
    renewed: string[];
    tried: {
      kind: string;
      text?: string;
      adopted: boolean;
      before?: number;
      after?: number;
      why?: string;
    } | null;
    proposals: string[];
  };
  lora?: { good: number; rewrite: number };
  diary?: { text: string; insight: string };
  notes_run?: string[];
};

export type Run = {
  id: string;
  day: string;
  trigger: string;
  status: string;
  steps: RunStep[];
  stats: RunStats;
  elapsed_ms: number;
  started_at: string;
  finished_at: string | null;
  error: string | null;
};

export type ReflectionSettings = {
  enabled: boolean;
  notes: boolean;
  lora: boolean;
  export_dir: string;
  export_dir_default: string;
};

export type ReflectionStatus = {
  running: boolean;
  step: StepName | null;
  due: string | null;
  night: boolean;
  character_id: string | null;
  unfinished: Run | null;
  notes: string[];
  candidates: Record<string, number>;
};

export type ReflectionInfo = {
  status: ReflectionStatus;
  settings: ReflectionSettings;
  runs: Run[];
};

export type Note = {
  id: string;
  kind: string;
  text: string;
  reason: string;
  status: string;
  before_score: number | null;
  after_score: number | null;
  renewals: number;
  created_at: string;
  expires_at: string;
};

export type ReflectionProposal = {
  id: string;
  kind: string;
  text: string;
  reason: string;
  status: string;
  run_ids: string[];
  created_at: string;
};

/** まだ決めていない手直しの提案か(未決と保留) */
export function isOpenProposal(p: { status: string }): boolean {
  return p.status === "pending" || p.status === "held";
}

export type Turn = { role: "user" | "assistant"; content: string };

export type Candidate = {
  id: string;
  kind: "good" | "rewrite";
  status: string;
  messages: Turn[];
  masked_messages: Turn[];
  masked_names: string[];
  rejected: string | null;
  situation: string;
  score: number | null;
  reason: string;
  created_at: string;
};

const RUN_STATUS: Record<string, string> = {
  running: "振り返り中",
  paused: "途中で止めた(続きは次に空いたとき)",
  done: "済み",
  failed: "失敗",
  stale: "古くなったので締めた",
};

const TRIGGER: Record<string, string> = {
  night: "夜",
  catchup: "翌日の空き時間",
  manual: "今すぐ",
};

const STEP_RESULT: Record<string, string> = {
  done: "済み",
  skipped: "省いた",
  failed: "できなかった",
};

/** 違反の種類・軸の名前(申し送りやぶれの一覧に出す) */
const KIND: Record<string, string> = {
  call_name: "呼び方の回数",
  too_long: "長すぎる",
  first_person: "一人称",
  politeness: "丁寧語",
  emoji: "絵文字",
  forbidden: "使わない言い回し・書式",
  empty: "空の返事",
  think_leak: "考えの漏れ",
  probe: "小テストの低下",
  "axis:A": "口調",
  "axis:B": "呼び方・名前・立場",
  "axis:C": "価値観・境界",
  "axis:D": "意見・内面",
};

export function runStatusText(status: string): string {
  return RUN_STATUS[status] ?? status;
}

export function triggerText(trigger: string): string {
  return TRIGGER[trigger] ?? trigger;
}

export function stepResultText(result: string | null): string {
  return result ? (STEP_RESULT[result] ?? result) : "まだ";
}

export function kindText(kind: string): string {
  return KIND[kind] ?? kind;
}

/** 1回分を1行にまとめる(一覧の見出し用) */
export function runSummary(run: Run): string {
  const parts: string[] = [];
  const read = run.stats.read;
  if (read?.user_messages !== undefined) parts.push(`会話 ${read.user_messages} 回`);
  const probe = run.stats.measure?.probe;
  if (probe && probe.rate !== null) parts.push(`小テスト ${Math.round(probe.rate)}%`);
  const drift = run.stats.measure?.drift ?? [];
  parts.push(drift.length ? `ぶれ ${drift.map((d) => kindText(d.kind)).join("・")}` : "ぶれなし");
  const tried = run.stats.fix?.tried;
  if (tried) parts.push(tried.adopted ? "申し送り 1 つ追加" : "申し送りは見送り");
  const lora = run.stats.lora;
  if (lora && lora.good + lora.rewrite > 0) parts.push(`候補 ${lora.good + lora.rewrite} 件`);
  if (run.elapsed_ms > 0) parts.push(`${Math.max(1, Math.round(run.elapsed_ms / 60000))} 分`);
  return parts.join("・");
}

/** 歯車に出す今の様子 */
export function statusLine(s: ReflectionStatus, enabled: boolean): string {
  if (!s.character_id) return "キャラを選んでいないので振り返りません";
  if (!enabled) return "夜の振り返りを切っています";
  if (s.running) return "いま振り返っています(話しかけると止まり、あとで続きから進めます)";
  if (s.unfinished) return "前回の振り返りが途中です。次に空いたとき続きから進めます";
  return "就寝時刻を過ぎて30分さわらないと始めます(逃したら翌日の空き時間に)";
}

/** 採用前に直した返事で、会話の最後(エヴァの返事)を置き換える */
export function withEditedReply(messages: Turn[], reply: string): Turn[] {
  const out = messages.map((m) => ({ ...m }));
  const last = out[out.length - 1];
  if (last && last.role === "assistant") last.content = reply;
  return out;
}

/** 申し送りの期限の残り(日)。過ぎていれば 0 */
export function daysLeft(expiresAt: string, now: Date = new Date()): number {
  const t = new Date(expiresAt).getTime();
  if (Number.isNaN(t)) return 0;
  return Math.max(0, Math.ceil((t - now.getTime()) / 86_400_000));
}
