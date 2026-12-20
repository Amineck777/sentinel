/**
 * 配布版で WebView の既定のキーを止める(ADR 0126 PR4)。
 *
 * WebView(Edge と同じ仕組み)は F5・Ctrl+R で読み込み直し、Ctrl+P で印刷を開く。
 * 常駐アプリでこれが起きると、会話の表示が消えたり、変な画面が出たりする。
 * 開発中(npm run tauri dev)は読み込み直しを使うので、配布版のときだけ止める。
 */

/** 止めるキーか(テストで確かめられるよう、判定だけを分けておく) */
export function isBrowserKey(e: {
  code: string;
  ctrlKey: boolean;
  shiftKey: boolean;
  altKey: boolean;
}): boolean {
  if (e.code === "F5" || e.code === "F12" || e.code === "BrowserRefresh") return true;
  if (e.ctrlKey && !e.altKey && (e.code === "KeyR" || e.code === "KeyP")) return true;
  // Ctrl+Shift+I(開発者ツール)
  if (e.ctrlKey && e.shiftKey && e.code === "KeyI") return true;
  return false;
}

/** 窓の入口(main.tsx など)で1回呼ぶ。配布版の Tauri の中だけで効く */
export function blockBrowserKeys(): void {
  if (!import.meta.env.PROD || !("__TAURI_INTERNALS__" in window)) return;
  window.addEventListener(
    "keydown",
    (e) => {
      if (isBrowserKey(e)) e.preventDefault();
    },
    { capture: true },
  );
}
