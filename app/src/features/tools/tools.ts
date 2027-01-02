/**
 * 歯車の「道具」(ADR 0123 PR5)の型と、画面に出す言葉の小さな計算。
 * 値はコアが持つ(GET/PUT /v1/tools/settings・/apps・/timers・/history)。
 */

/** 道具1つの設定(GET /v1/tools/settings の1件) */
export type ToolSetting = {
  id: string;
  description: string;
  risk: "read" | "write" | "destructive" | "external_send";
  network: boolean;
  enabled: boolean;
  /** 今効いている承認の段階。読むだけの道具は null(聞かない) */
  level: Level | null;
  default_level: Level | null;
  /** 歯車で選べる段階(消す道具は always だけ、読むだけは空) */
  levels: Level[];
};

export type Level = "always" | "session" | "never";

export type AppItem = { name: string; path: string };

export type TimerItem = { id: string; label: string; due_at: string; seconds_left: number };

export type ToolCallItem = {
  id: string;
  tool_id: string;
  arguments: Record<string, string>;
  status: string;
  error: string | null;
  risk: string;
  started_at: string;
  approval_id: string | null;
};

/** 道具の id を、画面に出す短い名前にする(知らない道具は id のまま) */
const TOOL_NAMES: Record<string, string> = {
  "files.search_files": "ファイルを探す",
  "files.read_file": "ファイルを読む",
  "files.write_note": "メモを作る",
  "files.append_note": "メモに書き足す",
  "files.move_file": "ファイルを移す",
  "files.trash_file": "ゴミ箱へ送る",
  "apps.open_app": "アプリを開く",
  "apps.open_url": "ページを開く",
  "system.set_timer": "タイマー",
  "system.get_info": "日時と PC の様子",
  "music.control": "音楽を操作する",
  "music.now_playing": "流れている曲を調べる",
  "web.search_web": "ネット検索",
  "web.fetch_page": "ページを読む",
};

export function toolName(id: string): string {
  return TOOL_NAMES[id] ?? id;
}

export const LEVEL_LABELS: Record<Level, string> = {
  always: "毎回聞く",
  session: "この会話の間は1回だけ聞く",
  never: "聞かない",
};

/** 段階の欄に出す言葉(読むだけの道具は選べないので説明だけ) */
export function levelText(t: ToolSetting): string {
  if (t.level === null) return "読むだけなので聞きません";
  if (t.levels.length <= 1) return `${LEVEL_LABELS[t.level]}(変えられません)`;
  return LEVEL_LABELS[t.level];
}

/** 実行の結末を、記録の一覧に出す言葉にする */
export function statusText(status: string): string {
  switch (status) {
    case "ok":
      return "できた";
    case "error":
      return "失敗";
    case "declined":
      return "やめた";
    case "timeout":
      return "時間切れ";
    case "cancelled":
      return "取り消し";
    case "blocked":
      return "止めた";
    default:
      return status;
  }
}

/** 残り時間を「2分05秒」「1時間03分」のように出す */
export function leftText(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  if (h > 0) return `${h}時間${pad(m)}分`;
  if (m > 0) return `${m}分${pad(sec)}秒`;
  return `${sec}秒`;
}

/** 記録の時刻(UTC の ISO)を、この PC の「12/12 09:30」の形にする */
export function shortTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** 記録1件の引数を1行にする(「path=議事録.md」) */
export function argsText(args: Record<string, string>): string {
  return Object.entries(args)
    .map(([k, v]) => `${k}=${v}`)
    .join(" ");
}

/** ファイルのパスから、アプリの名前の初期値を作る(拡張子を外したファイル名) */
export function nameFromPath(path: string): string {
  const base = path.split(/[\\/]/).pop() ?? "";
  return base.replace(/\.[^.]+$/, "");
}

/** アプリを足した一覧。同じ名前(大文字小文字・前後の空白は無視)があれば置き換える */
export function addApp(apps: AppItem[], item: AppItem): AppItem[] {
  const key = (s: string) => s.trim().toLowerCase();
  const rest = apps.filter((a) => key(a.name) !== key(item.name));
  return [...rest, { name: item.name.trim(), path: item.path.trim() }];
}
