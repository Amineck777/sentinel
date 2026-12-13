// 声かけの画面まわりの計算(proactive.ts)のテスト
import { describe, expect, it } from "vitest";
import { reasonText, shortTime, TRIGGERS } from "./proactive";

describe("proactive", () => {
  it("黙っている理由を日本語にする(知らない理由はそのまま)", () => {
    expect(reasonText("quiet_hours")).toBe("静かな時間帯なので黙っています");
    expect(reasonText("something_new")).toBe("something_new");
  });

  it("時刻を短く書く(今日なら時刻だけ)", () => {
    const now = new Date(2026, 11, 13, 10, 0);
    expect(shortTime(new Date(2026, 11, 13, 7, 5).toISOString(), now)).toBe("07:05");
    expect(shortTime(new Date(2026, 11, 14, 19, 30).toISOString(), now)).toBe("12/14 19:30");
    expect(shortTime("こわれた", now)).toBe("こわれた");
  });

  it("きっかけは7種類(コアの TRIGGER_KINDS と同じ)", () => {
    expect(TRIGGERS.map((t) => t.kind)).toEqual([
      "reminder",
      "plan",
      "welcome_back",
      "day",
      "long_work",
      "follow_up",
      "feeling",
    ]);
  });
});
