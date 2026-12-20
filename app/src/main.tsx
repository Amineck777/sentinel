import React from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./styles.css";
import { blockBrowserKeys } from "./features/keys/browserKeys";

// 配布版では WebView の読み込み直し(F5・Ctrl+R)や印刷(Ctrl+P)を止める(ADR 0126 PR4)
blockBrowserKeys();

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
