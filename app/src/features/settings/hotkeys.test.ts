// どこでも効くキー(ADR 0126 PR2)の画面側のテスト。様子の一言と、並びを確かめる
import { describe, expect, it } from "vitest";
import { HOTKEY_ACTIONS, hotkeyNote, type HotkeyStatus } from "./hotkeys";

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
