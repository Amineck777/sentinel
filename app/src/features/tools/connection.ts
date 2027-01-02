/**
 * 歯車の「つなぐアプリ」(ADR 0133)の型と、画面に出す言葉。
 * 値はコアが持つ(/v1/connections/calendar)。シークレットとトークンは画面には届かない。
 */

export type ConnectionState =
  | "no_client" // Google の登録(ID とシークレット)をまだ入れていない
  | "disconnected"
  | "connecting" // ブラウザでのログインを待っている
  | "connected"
  | "expired" // ログインが切れた
  | "changed"; // 相手の道具の形が変わり、確認を待っている

export type CalendarItem = { id: string; name: string };

export type Connection = {
  id: string;
  state: ConnectionState;
  has_client: boolean;
  /** 予定を入れる先。null なら自分のメインのカレンダー */
  calendar: CalendarItem | null;
  /** 形が変わって止めている道具(相手の側の名前) */
  changed: string[];
  error: string | null;
};

export const STATE_LABELS: Record<ConnectionState, string> = {
  no_client: "未接続",
  disconnected: "未接続",
  connecting: "ブラウザでのログインを待っています…",
  connected: "接続中",
  expired: "ログイン切れ",
  changed: "確認待ち",
};

/**
 * Google の「個人で使う登録」のページ。要る API の有効化と登録を、この1ページで済ませられる。
 * clientType=desktop: この PC で動くアプリ用 / isAgent=true: AI に使わせる登録(MCP に要る)
 */
export const GOOGLE_SETUP_URL =
  "https://console.cloud.google.com/auth/overview/personal?apis=ws,wsmcp,tasksmcp&clientType=desktop&isAgent=true";

/** 相手の道具の名前を、画面に出す言葉にする */
const REMOTE_NAMES: Record<string, string> = {
  list_calendars: "カレンダーの一覧",
  list_events: "予定を見る",
  search_events: "予定を探す",
  create_event: "予定を入れる",
};

export function changedText(changed: string[]): string {
  return changed.map((n) => REMOTE_NAMES[n] ?? n).join("・");
}

/**
 * 入れる先の選択肢。選んであるものが一覧に無くても(一覧を読めなかった・相手の側で消えた)、
 * 今の選択が空欄に見えないように足しておく。
 */
export function calendarOptions(list: CalendarItem[], chosen: CalendarItem | null): CalendarItem[] {
  return chosen && !list.some((c) => c.id === chosen.id) ? [...list, chosen] : list;
}
