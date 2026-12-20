// 記憶の窓の入口(memory.html)。チャット画面(main.tsx)とは別ページにして互いに影響させない。
import React from "react";
import { createRoot } from "react-dom/client";
import { MemoryApp } from "./features/memory/MemoryApp";
import "./styles.css";
import "./features/memory/memory.css";
import { blockBrowserKeys } from "./features/keys/browserKeys";
import { applyTheme, themeView } from "./theme/theme";

// 配布版では WebView の読み込み直し(F5・Ctrl+R)や印刷(Ctrl+P)を止める(ADR 0126 PR4)
blockBrowserKeys();

// 最初の描画の前にテーマの印を付けておく(シェルの設定が届くまで、いつもの色が一瞬出ないように)。
// 本当の設定が届いたら useAppliedTheme が付け直す(ADR 0128)
applyTheme(document.documentElement, themeView(null, window.location.search));

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <MemoryApp />
  </React.StrictMode>,
);
