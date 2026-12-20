// 起動画面の入口(splash.html。ADR 0127)。ほかの窓とは別ページにして、軽く・すぐ出るようにする
// (three.js や記憶の窓の部品は読み込まない)。
import React from "react";
import { createRoot } from "react-dom/client";
import { SplashApp } from "./features/splash/SplashApp";
import "./features/splash/splash.css";

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <SplashApp />
  </React.StrictMode>,
);
