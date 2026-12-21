// 夜の振り返り(reflection.ts)の画面まわりの計算のテスト
import { describe, expect, it } from "vitest";
import {
  daysLeft,
  kindText,
  runSummary,
  statusLine,
  stepResultText,
  withEditedReply,
  type ReflectionStatus,
  type Run,
} from "./reflection";

const run: Run = {
  id: "r1",
  day: "2026-12-21",
  trigger: "night",
  status: "done",
  steps: [],
  stats: {
    read: { user_messages: 12 },
    measure: {
      probe: { rate: 83.3, cases: 12, passed: 10, axes: {} },
      drift: [{ kind: "call_name", reason: "3/20 件" }],
    },
    fix: { renewed: [], tried: { kind: "call_name", adopted: true }, proposals: [] },
    lora: { good: 3, rewrite: 2 },
  },
  elapsed_ms: 7 * 60_000,
  started_at: "",
  finished_at: null,
  error: null,
};

const status: ReflectionStatus = {
  running: false,
  step: null,
  due: null,
  night: false,
  character_id: "eva",
  unfinished: null,
  notes: [],
  candidates: {},
};

describe("夜の振り返り", () => {
  it("1回分を1行にまとめる", () => {
    expect(runSummary(run)).toBe(
      "会話 12 回・小テスト 83%・ぶれ 呼び方の回数・申し送り 1 つ追加・候補 5 件・7 分",
    );
    const calm = { ...run, stats: { read: { user_messages: 0 } }, elapsed_ms: 0 };
    expect(runSummary(calm)).toBe("会話 0 回・ぶれなし");
  });

  it("名前を日本語にする(知らないものはそのまま)", () => {
    expect(kindText("axis:C")).toBe("価値観・境界");
    expect(kindText("new_kind")).toBe("new_kind");
    expect(stepResultText(null)).toBe("まだ");
    expect(stepResultText("skipped")).toBe("省いた");
  });

  it("今の様子の文", () => {
    expect(statusLine({ ...status, character_id: null }, true)).toContain("キャラを選んでいない");
    expect(statusLine(status, false)).toBe("夜の振り返りを切っています");
    expect(statusLine({ ...status, running: true }, true)).toContain("いま振り返っています");
    expect(statusLine({ ...status, unfinished: run }, true)).toContain("途中");
  });

  it("直した返事で会話の最後を置き換える(元は変えない)", () => {
    const msgs = [
      { role: "user" as const, content: "お茶を" },
      { role: "assistant" as const, content: "はい" },
    ];
    const got = withEditedReply(msgs, "かしこまりました。");
    expect(got[1].content).toBe("かしこまりました。");
    expect(msgs[1].content).toBe("はい");
  });

  it("申し送りの期限の残り日数", () => {
    const now = new Date("2026-12-21T00:00:00Z");
    expect(daysLeft("2026-12-23T12:00:00Z", now)).toBe(3);
    expect(daysLeft("2026-12-20T00:00:00Z", now)).toBe(0);
    expect(daysLeft("こわれた", now)).toBe(0);
  });
});
