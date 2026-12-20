// 起動画面の入口(splash.html。ADR 0127)。ほかの窓とは別ページにして、軽く・すぐ出るようにする
// (three.js や記憶の窓の部品は読み込まない)。
import React from "react";
import { createRoot } from "react-dom/client";
import { SplashApp } from "./features/splash/SplashApp";
import "./features/splash/splash.css";
import { blockBrowserKeys } from "./features/keys/browserKeys";

// 配布版では WebView の読み込み直し(F5・Ctrl+R)や印刷(Ctrl+P)を止める(ADR 0126 PR4)
blockBrowserKeys();

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <SplashApp />
  </React.StrictMode>,
);
