/**
 * どこでも効くキー(グローバルホットキー。ADR 0126)の画面側。
 * 登録はシェル(src-tauri/src/hotkeys.rs)だけが行い、画面は様子を聞いて出す・変えてと頼むだけ。
 */

/** キーで呼べる動き(hotkeys.rs の Action と同じ名前) */
export type HotkeyAction = "chat" | "voice" | "avatar";

/** 1つの動きの登録の様子(hotkeys.rs の HotkeyStatus と同じ形) */
export type HotkeyStatus = {
  action: HotkeyAction;
  /** 設定に書いてあるキー(空文字 = オフ) */
  configured: string;
  /** 実際に登録できたキー。代わりの候補になっていればそのキー。登録できなければ null */
  active: string | null;
  /** ok = 設定どおり / fallback = 代わりのキー / failed = 登録できない / off = オフ */
  state: "ok" | "fallback" | "failed" | "off";
};

/** 画面に出す並びと名前 */
export const HOTKEY_ACTIONS: readonly { action: HotkeyAction; label: string }[] = [
  { action: "chat", label: "チャットを出し入れ" },
  { action: "voice", label: "声で話す(長押し / 短く押す)" },
  { action: "avatar", label: "アバターを出す・隠す" },
];

/** シェルに3つのキーの様子を聞く */
export async function getHotkeys(): Promise<HotkeyStatus[]> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<HotkeyStatus[]>("get_hotkeys");
}

/** 1つの動きのキーを変える(空文字でオフ)。登録できなければ理由の文で失敗する */
export async function setHotkey(action: HotkeyAction, key: string): Promise<HotkeyStatus> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<HotkeyStatus>("set_hotkey", { action, key });
}

/** 様子を一言にする(歯車とキー一覧で使う)。キーそのものは別に出すので、ここは補足だけ */
export function hotkeyNote(s: HotkeyStatus | undefined): string {
  if (!s) return "";
  switch (s.state) {
    case "ok":
      return "";
    case "fallback":
      return `${s.configured} は他のアプリが使っているので、代わりのキーを使っています`;
    case "failed":
      return "登録できませんでした(他のアプリが使っている可能性があります)";
    case "off":
      return "オフ";
  }
}

/** キーを押して決めるときに読む、キーボードの知らせの一部(テストで作りやすいよう、必要なものだけ) */
export type KeyPress = {
  key: string;
  code: string;
  ctrlKey: boolean;
  altKey: boolean;
  shiftKey: boolean;
  metaKey: boolean;
};

/**
 * 押されたキーを「Ctrl+Alt+Q」の形にする(歯車の「変える」で使う)。
 * - 修飾キー(Ctrl・Alt・Shift・Win)だけを押している間は "wait"(続きのキーを待つ)
 * - 修飾キー無しの Esc は "cancel"(やめる)
 * - それ以外は "key"。使ってよいキーかどうかはシェル(hotkeys.rs の normalize)が決める
 * 主キーは文字(key)ではなく場所(code)で読む。日本語の配列や Shift で字が変わっても同じキーになるように
 */
export function keyFromPress(
  e: KeyPress,
): { kind: "wait" } | { kind: "cancel" } | { kind: "key"; text: string } {
  const modifierCodes = /^(Control|Alt|Shift|Meta|OS)(Left|Right)?$/;
  if (modifierCodes.test(e.code) || ["Control", "Alt", "Shift", "Meta", "OS"].includes(e.key)) {
    return { kind: "wait" };
  }
  const anyMod = e.ctrlKey || e.altKey || e.shiftKey || e.metaKey;
  if (e.code === "Escape" && !anyMod) return { kind: "cancel" };

  const parts: string[] = [];
  if (e.ctrlKey) parts.push("Ctrl");
  if (e.altKey) parts.push("Alt");
  if (e.shiftKey) parts.push("Shift");
  if (e.metaKey) parts.push("Win");
  // KeyQ → Q、Digit1 → 1。ほか(Space・F1・Slash など)はそのまま(シェルが読める名前)
  parts.push(e.code.replace(/^Key/, "").replace(/^Digit/, ""));
  return { kind: "key", text: parts.join("+") };
}
