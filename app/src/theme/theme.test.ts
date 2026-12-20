// テーマ(ADR 0128)の読み替えと <html> への印の付け方
import { describe, expect, it } from "vitest";
import { DEFAULT_SHELL_SETTINGS } from "../features/settings/shellSettings";
import {
  applyTheme,
  bubbleStyleIn,
  themeView,
  toBubbleStyle,
  toHudColor,
  toHudMotion,
  toTheme,
} from "./theme";

describe("テーマの読み替え", () => {
  it("知らない値は既定(HUD・シアン・ふつう)に戻す", () => {
    expect(toTheme("neon")).toBe("hud");
    expect(toTheme("classic")).toBe("classic");
    expect(toHudColor(undefined)).toBe("cyan");
    expect(toHudColor("amber")).toBe("amber");
    expect(toHudMotion("")).toBe("normal");
    expect(toHudMotion("off")).toBe("off");
  });

  it("既定の設定は HUD", () => {
    expect(themeView(null)).toEqual({ theme: "hud", color: "cyan", motion: "normal" });
  });

  it("設定の値を使い、ブラウザ開発ではアドレスの指定が勝つ", () => {
    const s = { ...DEFAULT_SHELL_SETTINGS, uiTheme: "classic", hudColor: "white" };
    expect(themeView(s)).toEqual({ theme: "classic", color: "white", motion: "normal" });
    expect(themeView(s, "?theme=hud&hudMotion=low")).toEqual({
      theme: "hud",
      color: "white",
      motion: "low",
    });
  });

  it("<html> に data-theme などを付ける", () => {
    // テストは DOM の無い環境で動くので、dataset だけを持つ入れ物で代わりにする
    const el = { dataset: {} as DOMStringMap } as HTMLElement;
    applyTheme(el, { theme: "hud", color: "amber", motion: "off" });
    expect(el.dataset.theme).toBe("hud");
    expect(el.dataset.hudColor).toBe("amber");
    expect(el.dataset.hudMotion).toBe("off");
  });

  it("アバターの吹き出しは HUD テーマのときだけ HUD の板になる", () => {
    const hud = themeView(null);
    const classic = themeView(null, "?theme=classic");
    expect(toBubbleStyle("glass")).toBe("hud");
    expect(bubbleStyleIn(hud, "hud")).toBe("hud");
    expect(bubbleStyleIn(hud, "paper")).toBe("paper");
    expect(bubbleStyleIn(classic, "hud")).toBe("paper");
  });
});
