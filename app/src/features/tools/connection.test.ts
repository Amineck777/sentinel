import { describe, expect, it } from "vitest";
import { calendarOptions, changedText } from "./connection";

describe("つなぐアプリ", () => {
  it("変わった道具を日本語で並べ、知らない名前はそのまま出す", () => {
    expect(changedText(["create_event", "new_tool"])).toBe("予定を入れる・new_tool");
  });

  it("選んであるカレンダーが一覧に無くても、選択肢に残す", () => {
    const own = { id: "a", name: "自分" };
    const gone = { id: "b", name: "仕事" };
    expect(calendarOptions([own], null)).toEqual([own]);
    expect(calendarOptions([own], own)).toEqual([own]);
    expect(calendarOptions([], gone)).toEqual([gone]);
  });
});
