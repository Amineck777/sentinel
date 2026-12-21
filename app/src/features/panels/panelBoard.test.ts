import { describe, expect, it } from "vitest";
import { formatLeft, PanelBoard, SHOW_MS, TIMER_GRACE_MS } from "./panelBoard";

const SRC = [{ n: 1, title: "天気", domain: "tenki.jp", url: "https://tenki.jp/" }];

describe("PanelBoard", () => {
  it("調べもの: 調べている → 出典つきで出す → しばらくで消える", () => {
    const b = new PanelBoard();
    b.searchStarted("t1", "明日の天気", null, 0);
    expect(b.current(10)).toMatchObject({ type: "search", state: "searching" });
    b.searchFinished("t1", true, 1000);
    b.sources("t1", SRC, 2000);
    expect(b.current(2001)).toMatchObject({ state: "done", sources: SRC });
    expect(b.current(2000 + SHOW_MS.searchDone)).toBeNull();
  });

  it("終わりの知らせが来なくても、調べている札は上限で消える", () => {
    const b = new PanelBoard();
    b.searchStarted("t1", "x", null, 0);
    expect(b.current(SHOW_MS.searching)).toBeNull();
  });

  it("別の調べものの終わり・出典は、いまの札に混ぜない", () => {
    const b = new PanelBoard();
    b.searchStarted("t2", "新しい方", null, 0);
    b.sources("t1", SRC, 10);
    expect(b.current(20)).toMatchObject({ id: "t2", sources: [] });
  });

  it("出典は5件まで", () => {
    const b = new PanelBoard();
    b.searchStarted("t1", "x", null, 0);
    const many = Array.from({ length: 8 }, (_, i) => ({ ...SRC[0], n: i + 1 }));
    b.sources("t1", many, 1);
    const p = b.current(2);
    expect(p?.type === "search" && p.sources.length).toBe(5);
  });

  it("道具の結果は新しい出来事で置きかわり、しばらくで消える", () => {
    const b = new PanelBoard();
    b.searchStarted("t1", "x", null, 0);
    b.toolResult("『買い物』というメモを作ります", true, null, 100);
    expect(b.current(101)).toMatchObject({ type: "tool", ok: true });
    expect(b.current(100 + SHOW_MS.tool)).toBeNull();
  });

  it("タイマーは出来事が無い間だけ出し、いちばん早く鳴るものを出す", () => {
    const b = new PanelBoard();
    b.toolResult("10分のタイマー", true, { id: "a", label: "会議", seconds: 600 }, 0);
    b.toolResult("3分のタイマー", true, { id: "b", label: "お茶", seconds: 180 }, 0);
    expect(b.current(1)).toMatchObject({ type: "timer", id: "b", dueAt: 180_000 });
    b.searchStarted("t1", "x", null, 10);
    expect(b.current(11)?.type).toBe("search");
    b.timerDone("b");
    expect(b.current(10 + SHOW_MS.searching)).toMatchObject({ type: "timer", id: "a" });
  });

  it("鳴ったのに知らせが来ないタイマーは、少し待って捨てる", () => {
    const b = new PanelBoard();
    b.toolResult("1分", true, { id: "a", label: "", seconds: 60 }, 0);
    expect(b.current(60_000)).not.toBeNull();
    expect(b.current(60_000 + TIMER_GRACE_MS)).toBeNull();
  });

  it("次に見直す時刻を返す", () => {
    const b = new PanelBoard();
    expect(b.nextChangeAt()).toBeNull();
    b.toolResult("x", true, null, 0);
    expect(b.nextChangeAt()).toBe(SHOW_MS.tool);
  });

  it("閉じたパネルは消える", () => {
    const b = new PanelBoard();
    b.toolResult("1分", true, { id: "a", label: "", seconds: 60 }, 0);
    b.dismiss("a");
    expect(b.current(1)).toBeNull();
  });
});

describe("formatLeft", () => {
  it("分:秒、1時間を超えたら時:分:秒。過ぎたら 0:00", () => {
    expect(formatLeft(185_000)).toBe("3:05");
    expect(formatLeft(3_723_000)).toBe("1:02:03");
    expect(formatLeft(-5)).toBe("0:00");
    expect(formatLeft(400)).toBe("0:01"); // 端数は切り上げ(0:00 の前に鳴らない)
  });
});
