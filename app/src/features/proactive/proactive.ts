/**
 * 声かけ(エヴァから話しかける機能。ADR 0124)の画面まわりの小さな計算。
 * コアの GET /v1/proactive の形と、黙っている理由の日本語、時刻の短い書き方。
 */

export type Volume = "low" | "normal" | "high" | "off";
export type TriggerKind =
  "reminder" | "plan" | "welcome_back" | "day" | "long_work" | "follow_up" | "feeling";

export type ProactiveSettings = {
  enabled: boolean;
  volume: Volume;
  quiet_start: string;
  quiet_end: string;
  fullscreen_quiet: boolean;
  snooze_minutes: number;
  triggers: Record<TriggerKind, boolean>;
};

export type ProactiveStatus = {
  settings: ProactiveSettings;
  reason: string;
  snoozed_until: string | null;
  today_count: number;
  daily_max?: number;
  next_allowed_at: string | null;
};

export type Reminder = { id: string; due_at: string; label: string };

export const VOLUMES: { value: Volume; label: string }[] = [
  { value: "low", label: "控えめ(2時間あけて、1日3回まで)" },
  { value: "normal", label: "ふつう(1時間あけて、1日6回まで)" },
  { value: "high", label: "多め(30分あけて、1日12回まで)" },
  { value: "off", label: "切る(リマインダーだけ知らせる)" },
];

export const TRIGGERS: { kind: TriggerKind; label: string }[] = [
  { kind: "reminder", label: "リマインダー(「7時に起こして」)" },
  { kind: "plan", label: "予定・約束(記憶にある今日・明日の予定)" },
  { kind: "welcome_back", label: "おかえり(30分以上離れて戻ったとき)" },
  { kind: "day", label: "朝の挨拶と、夜の「そろそろお休みに」" },
  { kind: "long_work", label: "長く作業しているときの休憩" },
  { kind: "follow_up", label: "話の続き(昨日の予定はどうだったか)" },
  { kind: "feeling", label: "気持ち(さみしい・話したいことがある)" },
];

export const SNOOZE_CHOICES = [30, 60, 120, 240];

/** 「声かけを試す」で選べるきっかけ */
export const TRY_CHOICES: { value: string; label: string }[] = [
  { value: "day_start", label: "朝の挨拶" },
  { value: "day_end", label: "夜の声かけ" },
  { value: "welcome_back", label: "おかえり" },
  { value: "long_work", label: "休憩のすすめ" },
  { value: "reminder", label: "リマインダー" },
];

const REASONS: Record<string, string> = {
  ok: "さきほど話しかけました",
  starting: "見回りを始めたところです",
  no_trigger: "いまは話しかける理由がありません",
  no_character: "キャラを選んでいないので話しかけません",
  off: "声かけを切っています",
  busy: "返事を作っている・承認を待っているので待っています",
  quiet_hours: "静かな時間帯なので黙っています",
  after_chat: "会話のすぐあとなので黙っています",
  snoozed: "「あとで」と言われたので黙っています",
  fullscreen: "全画面のアプリを使っているので黙っています",
  away: "席を外しているようなので黙っています",
  hidden: "アバターを隠しているので、予定とリマインダーだけ知らせます",
  interval: "前の声かけから間をあけています",
  daily_max: "今日の回数の上限に届きました",
  muted: "返事のなかったきっかけは、今日はお休みです",
  feeling_limit: "気持ちのきっかけは今日はもう使いました",
  interrupted: "言葉を考えている間に話しかけられたので、やめました",
};

export function reasonText(reason: string): string {
  return REASONS[reason] ?? reason;
}

/** ISO の時刻を、PC の時刻で「12/14 07:00」(今日なら「07:00」)にする */
export function shortTime(iso: string, now: Date = new Date()): string {
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return iso;
  const hm = `${String(t.getHours()).padStart(2, "0")}:${String(t.getMinutes()).padStart(2, "0")}`;
  const sameDay =
    t.getFullYear() === now.getFullYear() &&
    t.getMonth() === now.getMonth() &&
    t.getDate() === now.getDate();
  return sameDay ? hm : `${t.getMonth() + 1}/${t.getDate()} ${hm}`;
}

/** アバター窓を隠しているときのリマインダー・予定を、Windows の通知で出す(デスクトップアプリだけ) */
export async function notifyOs(title: string, body: string): Promise<void> {
  const n = await import("@tauri-apps/plugin-notification");
  let granted = await n.isPermissionGranted();
  if (!granted) granted = (await n.requestPermission()) === "granted";
  if (granted) n.sendNotification({ title, body });
}
