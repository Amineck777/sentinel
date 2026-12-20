/**
 * 起動画面(ADR 0127)が終わったか。チャット窓が起動のあいさつを始めてよいかを決めるのに使う。
 *
 * 以前は、コアにつながった時点(起動画面を出している最中)にあいさつが始まり、起動画面の裏で
 * エヴァがしゃべり出していた(作者の指摘 2026-12-20)。今は Rust がアバターとチャットを出したとき
 * (src-tauri/src/splash.rs の reveal)の知らせ `splash://finished` を待つ。
 * 先にイベントを待ち受けてから、すでに終わっていないかを聞く(その間に終わっても取りこぼさない)。
 * ブラウザ開発(Tauri が無い)には起動画面が無いので、最初から true。
 */
import { useEffect, useState } from "react";

const isTauri = () => "__TAURI_INTERNALS__" in window;

export function useSplashFinished(): boolean {
  const [finished, setFinished] = useState(() => !isTauri());

  useEffect(() => {
    if (!isTauri()) return;
    let unlisten: (() => void) | undefined;
    let cancelled = false;
    void (async () => {
      const { listen } = await import("@tauri-apps/api/event");
      const { invoke } = await import("@tauri-apps/api/core");
      const u = await listen("splash://finished", () => setFinished(true));
      if (cancelled) {
        u();
        return;
      }
      unlisten = u;
      if (await invoke<boolean>("splash_finished")) setFinished(true);
    })();
    return () => {
      cancelled = true;
      unlisten?.();
    };
  }, []);

  return finished;
}
