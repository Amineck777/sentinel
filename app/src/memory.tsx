// 記憶の窓の入口(memory.html)。チャット画面(main.tsx)とは別ページにして互いに影響させない。
import React from "react";
import { createRoot } from "react-dom/client";
import { MemoryApp } from "./features/memory/MemoryApp";
import "./styles.css";
import "./features/memory/memory.css";

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <MemoryApp />
  </React.StrictMode>,
);
