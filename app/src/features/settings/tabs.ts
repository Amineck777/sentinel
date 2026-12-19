/**
 * 歯車画面のタブ(ADR 0126 PR1)。
 *
 * 以前は 11 の見出しが1本の縦スクロールに並んでいて、目当ての設定まで長く送る必要があった。
 * 6 つのタブに分け、開いたときは前回のタブを開く(よく触る欄へすぐ戻れるように)。
 * タブの中身(どの欄がどのタブか)は SettingsPanel.tsx が決める。ここは名前と覚え方だけ。
 */

export type SettingsTabId = "look" | "motion" | "voice" | "behavior" | "keys" | "info";

export const SETTINGS_TABS: readonly { id: SettingsTabId; label: string; core: boolean }[] = [
  // core = コアにつながっていないと中身が出せないタブ(「コアに接続していません」を上に1つだけ出す)
  { id: "look", label: "見た目", core: false },
  { id: "motion", label: "動き", core: false },
  { id: "voice", label: "声", core: true },
  // 「〇〇の行動」の〇〇はキャラの名前に差し替える(tabLabel)
  { id: "behavior", label: "の行動", core: true },
  { id: "keys", label: "キー操作と窓", core: false },
  { id: "info", label: "情報", core: false },
];

/** タブに出す名前。「行動」タブだけはキャラの名前を前に付ける(名前が無い・汎用モードなら「キャラ」) */
export function tabLabel(id: SettingsTabId, characterName: string): string {
  const tab = SETTINGS_TABS.find((t) => t.id === id);
  if (!tab) return "";
  if (id !== "behavior") return tab.label;
  const name = characterName.trim();
  // 汎用モード(キャラを選んでいない)は ChatView が「汎用モード」という名前で渡してくる
  return `${name && name !== "汎用モード" ? name : "キャラ"}${tab.label}`;
}

/** 最後に開いたタブを覚えておく場所(この窓の localStorage。PC ごとの見た目の好みなので設定ファイルには入れない) */
const STORAGE_KEY = "sentinel.settings.tab";

/** 文字列をタブの名前に直す。知らない値(古い版の名前など)は先頭の「見た目」にする */
export function toTabId(v: unknown): SettingsTabId {
  return SETTINGS_TABS.some((t) => t.id === v) ? (v as SettingsTabId) : "look";
}

/** 前回のタブを読む。localStorage が使えない環境(テストなど)でも落ちないようにする */
export function loadLastTab(storage: Pick<Storage, "getItem"> | undefined = safeStorage()) {
  try {
    return toTabId(storage?.getItem(STORAGE_KEY));
  } catch {
    return toTabId(null);
  }
}

export function saveLastTab(
  id: SettingsTabId,
  storage: Pick<Storage, "setItem"> | undefined = safeStorage(),
) {
  try {
    storage?.setItem(STORAGE_KEY, id);
  } catch {
    // 保存できなくても困らない(次回は「見た目」から開くだけ)
  }
}

/** タブのキー操作(左右・上下の矢印、Home、End)で次に選ぶタブ。端まで行ったら反対の端へ回る */
export function nextTab(current: SettingsTabId, key: string): SettingsTabId | null {
  const ids = SETTINGS_TABS.map((t) => t.id);
  const i = ids.indexOf(current);
  switch (key) {
    case "ArrowDown":
    case "ArrowRight":
      return ids[(i + 1) % ids.length];
    case "ArrowUp":
    case "ArrowLeft":
      return ids[(i - 1 + ids.length) % ids.length];
    case "Home":
      return ids[0];
    case "End":
      return ids[ids.length - 1];
    default:
      return null;
  }
}

function safeStorage(): Storage | undefined {
  try {
    return typeof window === "undefined" ? undefined : window.localStorage;
  } catch {
    return undefined;
  }
}
