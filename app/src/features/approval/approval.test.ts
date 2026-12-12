import { describe, expect, it } from "vitest";
import { answerBody, argLines, riskLabel, secondsLeft, type ApprovalView } from "./approval";

const view: ApprovalView = {
  type: "approval_required",
  approval_id: "a1",
  tool_id: "files.trash_file",
  risk: "destructive",
  summary: "『a.txt』をゴミ箱へ移します",
  say: "マスター、『a.txt』をゴミ箱へ移します。よろしいでしょうか?",
  args: { path: "a.txt" },
  args_hash: "h1",
  session_id: "s1",
  expires_at: "2026-12-12T10:00:00+00:00",
  allow_session: false,
  allow_text: false,
};

describe("承認の画面の計算", () => {
  it("許可のときだけハッシュを返す", () => {
    expect(answerBody(view, { approvalId: "a1", decision: "approve", scope: "once" })).toEqual({
      decision: "approve",
      args_hash: "h1",
      scope: "once",
      via: "button",
    });
    expect(
      answerBody(view, { approvalId: "a1", decision: "decline", scope: "once" }).args_hash,
    ).toBeNull();
  });

  it("残り秒数は切り上げで、過ぎたら 0", () => {
    const end = Date.parse(view.expires_at);
    expect(secondsLeft(view.expires_at, end - 1500)).toBe(2);
    expect(secondsLeft(view.expires_at, end + 10)).toBe(0);
    expect(secondsLeft("壊れた時刻")).toBe(0);
  });

  it("危険度の札と引数の一覧", () => {
    expect(riskLabel("destructive")).toBe("消す操作");
    expect(riskLabel("write")).toBe("書き換える操作");
    expect(riskLabel("???")).toBe("操作");
    const lines = argLines({ path: "a\nb", n: 3, long: "x".repeat(300) });
    expect(lines[0]).toEqual({ key: "path", value: "a b" });
    expect(lines[1]).toEqual({ key: "n", value: "3" });
    expect(lines[2].value.length).toBe(200);
  });
});
