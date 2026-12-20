// どこでも効くキー(ADR 0126 PR2)の画面側のテスト。様子の一言と、並びを確かめる
import { describe, expect, it } from "vitest";
import {
  HOTKEY_ACTIONS,
  hotkeyNote,
  keyFromPress,
  type HotkeyStatus,
  type KeyPress,
} from "./hotkeys";

const st = (state: HotkeyStatus["state"], active: string | null = null): HotkeyStatus => ({
  action: "chat",
  configured: "Alt+Space",
  active,
  state,
});

describe("どこでも効くキー", () => {
  it("3つの動きを決まった順に出す", () => {
    expect(HOTKEY_ACTIONS.map((a) => a.action)).toEqual(["chat", "voice", "avatar"]);
  });

  it("様子を一言にする", () => {
    expect(hotkeyNote(st("ok", "Alt+Space"))).toBe("");
    expect(hotkeyNote(st("fallback", "Ctrl+Shift+Space"))).toContain("Alt+Space");
    expect(hotkeyNote(st("failed"))).toContain("登録できません");
    expect(hotkeyNote(st("off"))).toBe("オフ");
    expect(hotkeyNote(undefined)).toBe("");
  });
});

describe("キーを押して決める", () => {
  const press = (code: string, mods: Partial<KeyPress> = {}, key = ""): KeyPress => ({
    key,
    code,
    ctrlKey: false,
    altKey: false,
    shiftKey: false,
    metaKey: false,
    ...mods,
  });

  it("修飾キーだけのあいだは続きを待つ", () => {
    expect(keyFromPress(press("AltLeft", { altKey: true }, "Alt"))).toEqual({ kind: "wait" });
    expect(keyFromPress(press("ControlRight", { ctrlKey: true }, "Control"))).toEqual({
      kind: "wait",
    });
  });

  it("修飾キー無しの Esc はやめる", () => {
    expect(keyFromPress(press("Escape", {}, "Escape"))).toEqual({ kind: "cancel" });
  });

  it("Ctrl → Alt → Shift → Win → キーの順にそろえる", () => {
    expect(keyFromPress(press("KeyQ", { altKey: true, ctrlKey: true }, "q"))).toEqual({
      kind: "key",
      text: "Ctrl+Alt+Q",
    });
    expect(keyFromPress(press("Space", { altKey: true, shiftKey: true }, " "))).toEqual({
      kind: "key",
      text: "Alt+Shift+Space",
    });
    expect(keyFromPress(press("Digit1", { metaKey: true, shiftKey: true }, "!"))).toEqual({
      kind: "key",
      text: "Shift+Win+1",
    });
  });

  it("修飾キー無しのキーもそのまま返す(使えるかはシェルが決める)", () => {
    expect(keyFromPress(press("KeyA", {}, "a"))).toEqual({ kind: "key", text: "A" });
  });
});
