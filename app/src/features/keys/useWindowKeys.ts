/**
 * 窓の中のキーを受け取るフック(ADR 0126 PR4)。どのキーが何かは keymap.ts の表で決まる。
 * 当たったキーは既定の動き(ブラウザの動き)を止めてから、渡された処理を呼ぶ。
 */
import { useEffect, useRef } from "react";
import { findWindowKey, isTypingTarget, type KeyScope, type WindowKeyAction } from "./keymap";

export type WindowKeyHandlers = Partial<Record<WindowKeyAction, () => void>>;

export function useWindowKeys(scope: Exclude<KeyScope, "all">, handlers: WindowKeyHandlers) {
  // 処理は描画のたびに作り直されるので、最新のものを覚えておき、登録は1回だけにする
  const ref = useRef(handlers);
  useEffect(() => {
    ref.current = handlers;
  });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // ほかの処理(歯車のキーを決めている最中など)が先に止めたものは見ない
      if (e.defaultPrevented) return;
      const action = findWindowKey(scope, e, isTypingTarget(e.target));
      if (!action) return;
      const run = ref.current[action];
      if (!run) return;
      e.preventDefault();
      if (e.repeat && action !== "escape") return; // 押しっぱなしで開閉を繰り返さない
      run();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [scope]);
}
