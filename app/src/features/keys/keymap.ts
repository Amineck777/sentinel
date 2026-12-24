/**
 * 窓の中のキー(ADR 0126 PR4)。
 *
 * どの窓でどのキーが何をするかを、ここ1か所にまとめる。
 * Ctrl+/ のキー一覧(KeyHelp.tsx)と、実際にキーを受け取る処理(useWindowKeys)の両方がこの表を読むので、
 * 一覧に書いてあることと動きがずれない。キーを足すときは、この表に1行足して、受け取る側に動きを書く。
 *
 * 窓の中のキーは固定(変えられるのは「どこでも効くキー」だけ。設計 v0.1 の決定)。
 * 承認カードには一発で許可するキーを付けない(打ち間違いで許可しないため。ADR 0123・0126)。
 */

/** キーが効く窓 */
export type KeyScope = "chat" | "avatar" | "memory" | "all";

/** キーで呼べる動き(窓の中だけ) */
export type WindowKeyAction =
  | "help" // キー一覧を出す・閉じる
  | "settings" // 歯車を開く・閉じる
  | "memory" // 記憶の窓を開く
  | "focusInput" // 入力欄へ移る
  | "escape" // 開いているものを閉じる。何も無ければエヴァの声を止める
  | "history" // 入力欄が空のとき、前に送った文を呼び戻す(入力欄が自分で受け取る)
  | "send" // 送る(入力欄が自分で受け取る)
  | "camera-full"
  | "camera-bust"
  | "camera-face"
  | "camera-reset"
  | "memory-tab-1" // 記憶の窓のタブ(左から順)
  | "memory-tab-2"
  | "memory-tab-3"
  | "memory-tab-4"
  | "memory-tab-5"
  | "approval"; // 承認カードのボタン(Tab で選んで Enter。一覧に出すだけ)

/** キーの決まり。code はキーボードの場所(配列や Shift で字が変わっても同じ) */
type KeyMatch = { code: string; ctrl?: boolean; alt?: boolean; shift?: boolean };

export type WindowKey = {
  action: WindowKeyAction;
  scope: KeyScope;
  /** 一覧に出すキーの書き方 */
  keys: string;
  /** 一覧に出す説明 */
  label: string;
  /** この表で受け取るキー。無いものは一覧に出すだけ(入力欄やボタンが自分で受け取る) */
  match?: KeyMatch[];
};

/** 窓の中のキーの表。一覧はこの順に並ぶ */
export const WINDOW_KEYS: readonly WindowKey[] = [
  // --- どの窓でも ---
  {
    action: "help",
    scope: "all",
    keys: "Ctrl+/ または F1",
    label: "キー一覧を出す・閉じる",
    match: [{ code: "Slash", ctrl: true }, { code: "F1" }],
  },
  {
    action: "settings",
    scope: "all",
    keys: "Ctrl+,",
    label: "設定(歯車)を開く・閉じる",
    match: [{ code: "Comma", ctrl: true }],
  },
  // --- チャット窓 ---
  { action: "send", scope: "chat", keys: "Enter / Shift+Enter", label: "送る / 改行" },
  {
    action: "history",
    scope: "chat",
    keys: "↑ / ↓",
    label: "入力欄が空のとき、前に送った文を呼び戻す",
  },
  {
    action: "focusInput",
    scope: "chat",
    keys: "Ctrl+L",
    label: "入力欄へ移る",
    match: [{ code: "KeyL", ctrl: true }],
  },
  {
    action: "memory",
    scope: "chat",
    keys: "Ctrl+M",
    label: "記憶の窓を開く",
    match: [{ code: "KeyM", ctrl: true }],
  },
  {
    action: "escape",
    scope: "chat",
    keys: "Esc",
    label: "開いているものを閉じる。何も開いていなければ声を止める",
    match: [{ code: "Escape" }],
  },
  {
    action: "approval",
    scope: "chat",
    keys: "Tab → Enter",
    label: "承認カードのボタンを選んで押す(一発で許可するキーはありません)",
  },
  // --- アバター窓(アバターをクリックしてから) ---
  {
    action: "camera-full",
    scope: "avatar",
    keys: "1",
    label: "カメラを全身に",
    match: [{ code: "Digit1" }, { code: "Numpad1" }],
  },
  {
    action: "camera-bust",
    scope: "avatar",
    keys: "2",
    label: "カメラを胸から上に",
    match: [{ code: "Digit2" }, { code: "Numpad2" }],
  },
  {
    action: "camera-face",
    scope: "avatar",
    keys: "3",
    label: "カメラを顔に",
    match: [{ code: "Digit3" }, { code: "Numpad3" }],
  },
  {
    action: "camera-reset",
    scope: "avatar",
    keys: "0",
    label: "カメラを正面に戻す",
    match: [{ code: "Digit0" }, { code: "Numpad0" }],
  },
  // --- 記憶の窓(タブの並びは memory/memoryWindow.ts の MEMORY_TABS) ---
  {
    action: "memory-tab-1",
    scope: "memory",
    keys: "Ctrl+1",
    label: "記憶(一覧・グラフ)",
    match: [{ code: "Digit1", ctrl: true }],
  },
  {
    action: "memory-tab-2",
    scope: "memory",
    keys: "Ctrl+2",
    label: "知識(手元の資料)",
    match: [{ code: "Digit2", ctrl: true }],
  },
  {
    action: "memory-tab-3",
    scope: "memory",
    keys: "Ctrl+3",
    label: "確認待ち",
    match: [{ code: "Digit3", ctrl: true }],
  },
  {
    action: "memory-tab-4",
    scope: "memory",
    keys: "Ctrl+4",
    label: "様子(気持ち・夜の振り返り・申し送り)",
    match: [{ code: "Digit4", ctrl: true }],
  },
  {
    action: "memory-tab-5",
    scope: "memory",
    keys: "Ctrl+5",
    label: "記録(参照履歴・変更の記録・不具合の記録)",
    match: [{ code: "Digit5", ctrl: true }],
  },
];

/** キーボードの知らせのうち、ここで読むもの(テストで作りやすいように必要なものだけ) */
export type KeyEventLike = {
  code: string;
  ctrlKey: boolean;
  altKey: boolean;
  shiftKey: boolean;
  metaKey: boolean;
  /** 日本語入力で変換している途中なら true(そのときは何もしない) */
  isComposing?: boolean;
  repeat?: boolean;
};

/**
 * 押されたキーに当たる動きを探す。無ければ null。
 * - 日本語入力の変換中は何もしない(Esc で変換を取り消すときなどに反応しないため)
 * - 修飾キーは「決まりどおり」に押されているときだけ当たる(Ctrl+Shift+M は Ctrl+M ではない)
 * - typing = 入力欄で字を打っているとき。修飾キー無しのキー(1・2 など)は入力の邪魔なので当てない
 *   (Esc と F1 は打っている途中でも使う)
 */
export function findWindowKey(
  scope: Exclude<KeyScope, "all">,
  e: KeyEventLike,
  typing = false,
): WindowKeyAction | null {
  if (e.isComposing || e.metaKey) return null;
  for (const k of WINDOW_KEYS) {
    if (k.scope !== scope && k.scope !== "all") continue;
    for (const m of k.match ?? []) {
      if (m.code !== e.code) continue;
      if (!!m.ctrl !== e.ctrlKey || !!m.alt !== e.altKey || !!m.shift !== e.shiftKey) continue;
      const plain = !m.ctrl && !m.alt;
      if (typing && plain && m.code !== "Escape" && m.code !== "F1") continue;
      return k.action;
    }
  }
  return null;
}

/** 一覧に出す、その窓のキー(どの窓でも効くものを先に) */
export function keysFor(scope: Exclude<KeyScope, "all">): WindowKey[] {
  return WINDOW_KEYS.filter((k) => k.scope === "all" || k.scope === scope);
}

/** 字を打つ場所(入力欄・選ぶ箱など)にいるか。そこでは修飾キー無しのキーを横取りしない */
export function isTypingTarget(el: EventTarget | null): boolean {
  if (!(el instanceof HTMLElement)) return false;
  const tag = el.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el.isContentEditable;
}
