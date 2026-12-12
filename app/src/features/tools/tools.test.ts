import { describe, expect, it } from "vitest";
import {
  addApp,
  argsText,
  leftText,
  levelText,
  nameFromPath,
  statusText,
  toolName,
  type ToolSetting,
} from "./tools";

const base: ToolSetting = {
  id: "files.write_note",
  description: "",
  risk: "write",
  network: false,
  enabled: true,
  level: "always",
  default_level: "always",
  levels: ["always", "session", "never"],
};

describe("道具の画面の言葉", () => {
  it("道具の名前と結末", () => {
    expect(toolName("files.trash_file")).toBe("ゴミ箱へ送る");
    expect(toolName("mcp.unknown")).toBe("mcp.unknown");
    expect(statusText("declined")).toBe("やめた");
    expect(statusText("weird")).toBe("weird");
  });

  it("段階の言葉(読むだけ・変えられない・ふつう)", () => {
    expect(levelText({ ...base, level: null, levels: [] })).toBe("読むだけなので聞きません");
    expect(levelText({ ...base, risk: "destructive", levels: ["always"] })).toBe(
      "毎回聞く(変えられません)",
    );
    expect(levelText({ ...base, level: "session" })).toBe("この会話の間は1回だけ聞く");
  });

  it("残り時間", () => {
    expect(leftText(5)).toBe("5秒");
    expect(leftText(125)).toBe("2分05秒");
    expect(leftText(3780)).toBe("1時間03分");
    expect(leftText(-3)).toBe("0秒");
  });

  it("引数とアプリ名", () => {
    expect(argsText({ path: "議事録.md", dest: "古い" })).toBe("path=議事録.md dest=古い");
    expect(nameFromPath("C:\\Program Files\\App\\Notepad.exe")).toBe("Notepad");
    expect(nameFromPath("/Applications/Safari.app")).toBe("Safari");
  });

  it("同じ名前のアプリは置き換える", () => {
    const a = addApp([{ name: "メモ帳", path: "a.exe" }], { name: " メモ帳 ", path: "b.exe" });
    expect(a).toEqual([{ name: "メモ帳", path: "b.exe" }]);
    expect(addApp(a, { name: "電卓", path: "c.exe" })).toHaveLength(2);
  });
});
