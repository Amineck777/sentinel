import { describe, expect, it } from "vitest";
import { decide, DEFAULT_TIMING, type StageState, type StartupStatus } from "./splashFlow";

/** コアの答えを作る(段階の状態と eva の説明だけ変える) */
function status(memory: StageState, eva: StageState, detail = "", done?: boolean): StartupStatus {
  const finished = (s: StageState) => s === "ok" || s === "skipped" || s === "failed";
  return {
    stages: [
      { id: "core", state: "ok", detail: "" },
      { id: "memory", state: memory, detail: "" },
      { id: "eva", state: eva, detail },
    ],
    done: done ?? (finished(memory) && finished(eva)),
    warmup: true,
    elapsed_sec: 1,
    timing: DEFAULT_TIMING,
  };
}

const base = { doneForMs: null, coreTimeoutMs: 30_000 };

describe("起動画面の決まり(splashFlow.decide)", () => {
  it("コアに届く前はコア起動が点滅し、8秒で「まだ応答がありません」", () => {
    const v = decide({ ...base, status: null, elapsedMs: 1_000 });
    expect(v.phase).toBe("waiting");
    expect(v.marks.core).toBe("on");
    expect(v.message).toBe("コアを起動しています…");
    expect(v.sub).toBe("");
    expect(decide({ ...base, status: null, elapsedMs: 9_000 }).sub).toBe("まだ応答がありません…");
  });

  it("コアが時間内に起きなければ失敗にする", () => {
    const v = decide({ ...base, status: null, elapsedMs: 30_000 });
    expect(v.phase).toBe("failed");
    expect(v.marks.core).toBe("ng");
    expect(v.message).toBe("コアを起動できませんでした");
  });

  it("エヴァを起こしている間は説明を出し、進み具合を時間で伸ばす", () => {
    const st = status("ok", "running", "モデルを GPU に読み込み中");
    const a = decide({ ...base, status: st, elapsedMs: 2_000 });
    const b = decide({ ...base, status: st, elapsedMs: 10_000 });
    expect(a.message).toBe("エヴァを起こしています…");
    expect(a.sub).toBe("モデルを GPU に読み込み中");
    expect(a.marks).toEqual({ core: "ok", memory: "ok", eva: "on" });
    expect(b.progress).toBeGreaterThan(a.progress);
    expect(b.progress).toBeLessThan(1);
  });

  it("20秒で「先に開く」を出し、40秒で自動で開く", () => {
    const st = status("ok", "running", "モデルを GPU に読み込み中");
    expect(decide({ ...base, status: st, elapsedMs: 19_000 }).offerSkip).toBe(false);
    const slow = decide({ ...base, status: st, elapsedMs: 21_000 });
    expect(slow.offerSkip).toBe(true);
    expect(slow.sub).toBe("いつもより時間がかかっています");
    const open = decide({ ...base, status: st, elapsedMs: 40_000 });
    expect(open.phase).toBe("finishing");
    expect(open.message).toBe("先に開きます");
  });

  it("早く済んでも最短の時間までは待つ(チラつき防止)", () => {
    const st = status("ok", "ok");
    expect(decide({ ...base, status: st, elapsedMs: 500, doneForMs: 0 }).phase).toBe("waiting");
    const v = decide({ ...base, status: st, elapsedMs: 1_300, doneForMs: 800 });
    expect(v.phase).toBe("finishing");
    expect(v.message).toBe("準備ができました");
    expect(v.progress).toBe(1);
  });

  it("Ollama が無いときは理由を少し見せてから開く", () => {
    const st = status("ok", "skipped", "エヴァの頭脳(Ollama)が見つかりません");
    const reading = decide({ ...base, status: st, elapsedMs: 3_000, doneForMs: 500 });
    expect(reading.phase).toBe("waiting");
    expect(reading.message).toBe("エヴァの頭脳(Ollama)が見つかりません");
    expect(reading.marks.eva).toBe("skip");
    const v = decide({ ...base, status: st, elapsedMs: 5_000, doneForMs: 2_100 });
    expect(v.phase).toBe("finishing");
    expect(v.message).toBe("このまま開きます");
  });

  it("先読みオフは理由を見せずにすぐ開く", () => {
    const st = status("ok", "skipped", "先読みはオフです");
    const v = decide({ ...base, status: st, elapsedMs: 1_500, doneForMs: 0 });
    expect(v.phase).toBe("finishing");
    expect(v.message).toBe("準備ができました");
  });

  it("失敗した段階は赤い印にする", () => {
    const st = status("ok", "failed", "モデルを読み込めませんでした");
    expect(decide({ ...base, status: st, elapsedMs: 2_000, doneForMs: 0 }).marks.eva).toBe("ng");
  });
});
