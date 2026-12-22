// 窓の中のキー(ADR 0126 PR4)のテスト。表の引き方・配布版で止めるキー・前の文の呼び戻し
import { describe, expect, it } from "vitest";
import { isBrowserKey } from "./browserKeys";
import { HISTORY_MAX, pushHistory, stepHistory } from "./history";
import { findWindowKey, keysFor, WINDOW_KEYS, type KeyEventLike } from "./keymap";

const key = (code: string, mods: Partial<KeyEventLike> = {}): KeyEventLike => ({
  code,
  ctrlKey: false,
  altKey: false,
  shiftKey: false,
  metaKey: false,
  ...mods,
});

describe("窓の中のキーの表", () => {
  it("チャット窓のキーを引ける", () => {
    expect(findWindowKey("chat", key("Slash", { ctrlKey: true }))).toBe("help");
    expect(findWindowKey("chat", key("F1"))).toBe("help");
    expect(findWindowKey("chat", key("Comma", { ctrlKey: true }))).toBe("settings");
    expect(findWindowKey("chat", key("KeyM", { ctrlKey: true }))).toBe("memory");
    expect(findWindowKey("chat", key("KeyL", { ctrlKey: true }))).toBe("focusInput");
    expect(findWindowKey("chat", key("Escape"))).toBe("escape");
  });

  it("修飾キーが違えば当たらない", () => {
    expect(findWindowKey("chat", key("KeyM", { ctrlKey: true, shiftKey: true }))).toBeNull();
    expect(findWindowKey("chat", key("KeyM"))).toBeNull();
    expect(findWindowKey("chat", key("Slash", { ctrlKey: true, metaKey: true }))).toBeNull();
  });

  it("日本語の変換中は何もしない", () => {
    expect(findWindowKey("chat", key("Escape", { isComposing: true }))).toBeNull();
  });

  it("アバター窓は数字でカメラ。チャット窓では数字に反応しない", () => {
    expect(findWindowKey("avatar", key("Digit1"))).toBe("camera-full");
    expect(findWindowKey("avatar", key("Numpad3"))).toBe("camera-face");
    expect(findWindowKey("avatar", key("Digit0"))).toBe("camera-reset");
    expect(findWindowKey("chat", key("Digit1"))).toBeNull();
    expect(findWindowKey("avatar", key("KeyM", { ctrlKey: true }))).toBeNull();
  });

  it("記憶の窓は Ctrl+数字でタブを切り替える(字を打っている途中でも)", () => {
    expect(findWindowKey("memory", key("Digit1", { ctrlKey: true }))).toBe("memory-tab-1");
    expect(findWindowKey("memory", key("Digit4", { ctrlKey: true }), true)).toBe("memory-tab-4");
    expect(findWindowKey("memory", key("Digit1"))).toBeNull();
  });

  it("字を打っている途中は修飾キー無しのキーを横取りしない(Esc と F1 は使う)", () => {
    expect(findWindowKey("avatar", key("Digit1"), true)).toBeNull();
    expect(findWindowKey("chat", key("Escape"), true)).toBe("escape");
    expect(findWindowKey("chat", key("F1"), true)).toBe("help");
    expect(findWindowKey("chat", key("KeyL", { ctrlKey: true }), true)).toBe("focusInput");
  });

  it("承認カードに一発で許可するキーは無い", () => {
    const approval = WINDOW_KEYS.find((k) => k.action === "approval");
    expect(approval?.match).toBeUndefined();
  });

  it("同じキーが同じ窓で2つの動きに使われていない", () => {
    for (const scope of ["chat", "avatar", "memory"] as const) {
      const seen = new Set<string>();
      for (const k of keysFor(scope)) {
        for (const m of k.match ?? []) {
          const id = `${m.ctrl ? "C" : ""}${m.alt ? "A" : ""}${m.shift ? "S" : ""}+${m.code}`;
          expect(seen.has(id), `${scope} ${id}`).toBe(false);
          seen.add(id);
        }
      }
    }
  });
});

describe("配布版で止める WebView のキー", () => {
  const k = (code: string, ctrlKey = false, shiftKey = false) => ({
    code,
    ctrlKey,
    shiftKey,
    altKey: false,
  });
  it("読み込み直し・印刷・開発者ツールを止める", () => {
    expect(isBrowserKey(k("F5"))).toBe(true);
    expect(isBrowserKey(k("KeyR", true))).toBe(true);
    expect(isBrowserKey(k("KeyR", true, true))).toBe(true);
    expect(isBrowserKey(k("KeyP", true))).toBe(true);
    expect(isBrowserKey(k("KeyI", true, true))).toBe(true);
  });
  it("ほかのキーは止めない", () => {
    expect(isBrowserKey(k("KeyR"))).toBe(false);
    expect(isBrowserKey(k("KeyM", true))).toBe(false);
    expect(isBrowserKey(k("F1"))).toBe(false);
  });
});

describe("前に送った文の呼び戻し", () => {
  it("新しい順に覚え、同じ文が続けば1つ", () => {
    let h: string[] = [];
    h = pushHistory(h, "おはよう");
    h = pushHistory(h, "天気は?");
    h = pushHistory(h, "天気は?");
    h = pushHistory(h, "  ");
    expect(h).toEqual(["天気は?", "おはよう"]);
  });

  it("覚える数には上限がある", () => {
    let h: string[] = [];
    for (let i = 0; i < HISTORY_MAX + 5; i++) h = pushHistory(h, `文${i}`);
    expect(h).toHaveLength(HISTORY_MAX);
    expect(h[0]).toBe(`文${HISTORY_MAX + 4}`);
  });

  it("↑ で古い方へ、↓ で新しい方へ、最後は空に戻る", () => {
    const h = ["新", "古"];
    expect(stepHistory(h, -1, "up")).toEqual({ index: 0, text: "新" });
    expect(stepHistory(h, 0, "up")).toEqual({ index: 1, text: "古" });
    expect(stepHistory(h, 1, "up")).toBeNull();
    expect(stepHistory(h, 1, "down")).toEqual({ index: 0, text: "新" });
    expect(stepHistory(h, 0, "down")).toEqual({ index: -1, text: "" });
    expect(stepHistory(h, -1, "down")).toBeNull();
    expect(stepHistory([], -1, "up")).toBeNull();
  });
});
