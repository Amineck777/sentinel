// 歯車のタブ(ADR 0126 PR1)のテスト。覚え方・名前・矢印キーでの移り方を確かめる
import { describe, expect, it } from "vitest";
import { loadLastTab, nextTab, saveLastTab, SETTINGS_TABS, tabLabel, toTabId } from "./tabs";

describe("歯車のタブ", () => {
  it("タブは 6 つで、名前が重ならない", () => {
    const ids = SETTINGS_TABS.map((t) => t.id);
    expect(ids).toHaveLength(6);
    expect(new Set(ids).size).toBe(6);
  });

  it("知らない値は「見た目」にする", () => {
    expect(toTabId("voice")).toBe("voice");
    expect(toTabId("avatar")).toBe("look"); // 古い版の名前など
    expect(toTabId(null)).toBe("look");
  });

  it("「行動」タブだけキャラの名前を付ける", () => {
    expect(tabLabel("behavior", "エヴァ")).toBe("エヴァの行動");
    expect(tabLabel("behavior", " ")).toBe("キャラの行動");
    expect(tabLabel("behavior", "汎用モード")).toBe("キャラの行動");
    expect(tabLabel("voice", "エヴァ")).toBe("声");
  });

  it("前回のタブを覚えて、読み出せる", () => {
    const box = new Map<string, string>();
    const storage = {
      getItem: (k: string) => box.get(k) ?? null,
      setItem: (k: string, v: string) => void box.set(k, v),
    };
    expect(loadLastTab(storage)).toBe("look");
    saveLastTab("keys", storage);
    expect(loadLastTab(storage)).toBe("keys");
  });

  it("保存先が壊れていても落ちない", () => {
    const broken = {
      getItem: () => {
        throw new Error("denied");
      },
      setItem: () => {
        throw new Error("denied");
      },
    };
    expect(loadLastTab(broken)).toBe("look");
    expect(() => saveLastTab("info", broken)).not.toThrow();
  });

  it("矢印キーで隣へ、端では反対の端へ回る", () => {
    expect(nextTab("look", "ArrowDown")).toBe("motion");
    expect(nextTab("look", "ArrowUp")).toBe("info");
    expect(nextTab("info", "ArrowRight")).toBe("look");
    expect(nextTab("voice", "Home")).toBe("look");
    expect(nextTab("voice", "End")).toBe("info");
    expect(nextTab("voice", "a")).toBeNull();
  });
});
