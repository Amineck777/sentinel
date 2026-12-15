// アバターの演出係(avatarDirector.ts)のテスト。会話の出来事から決まる状態の優先度と、吹き出し・表情の送り方を確かめる。
//
// 窓どうしの通信(cueChannel.ts)は Tauri や BroadcastChannel を使うので、ここでは偽物に差し替えて
// 「何を送ったか」だけを記録する。タイマー(吹き出しの後に待機へ戻る)は偽の時計で進める。
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AvatarCue } from "./cueChannel";

// 送った合図の記録と、アバター窓からの hello を起こすための口
const sent: AvatarCue[] = [];
let helloHandler: (() => void) | null = null;

vi.mock("./cueChannel", () => ({
  sendCue: (cue: AvatarCue) => {
    sent.push(cue);
  },
  onHello: (cb: () => void) => {
    helloHandler = cb;
    return () => {
      helloHandler = null;
    };
  },
}));

// vi.mock は import より先に効く(Vitest が巻き上げる)ので、ここで読む演出係は偽物の通信を使う
const { AvatarDirector } = await import("./avatarDirector");

/** 最後に送った状態の合図 */
function lastState(): string | undefined {
  const states = sent.filter((c) => c.kind === "state");
  const last = states[states.length - 1];
  return last && last.kind === "state" ? last.state : undefined;
}

describe("AvatarDirector", () => {
  beforeEach(() => {
    sent.length = 0;
    // window.setTimeout を使うので、Node でも window を用意して偽の時計に任せる
    vi.useFakeTimers();
    vi.stubGlobal("window", globalThis);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("入力中は listening、送ると thinking(送信ではうなずく)", () => {
    const d = new AvatarDirector();
    d.setTyping(true);
    expect(lastState()).toBe("listening");
    d.startTurn(true);
    expect(sent.some((c) => c.kind === "nod")).toBe(true);
    expect(lastState()).toBe("thinking");
    d.dispose();
  });

  it("声なしでは、返事が流れ始めたら speaking になり吹き出しを送る", () => {
    const d = new AvatarDirector();
    d.startTurn(false);
    d.token("こんにちは");
    expect(lastState()).toBe("speaking");
    expect(sent).toContainEqual({ kind: "bubble", text: "こんにちは", final: false });
    d.dispose();
  });

  it("声が来る見込みのときは、返事の文字が来ても thinking のまま待つ", () => {
    const d = new AvatarDirector();
    d.setVoiceExpected(true);
    d.startTurn(false);
    d.token("はい");
    expect(lastState()).toBe("thinking");
    // 声が届いて鳴り始めたら speaking、鳴り終わったら idle(実際の順: 届く → 鳴る → 鳴り終わる)
    d.audioArrived();
    d.audioActivity(true);
    expect(lastState()).toBe("speaking");
    d.audioActivity(false);
    d.messageDone();
    expect(lastState()).toBe("idle");
    d.dispose();
  });

  it("声が出なかった返事は、最後の吹き出しを読む時間だけ speaking にして待機へ戻る", () => {
    const d = new AvatarDirector();
    d.startTurn(false);
    d.token("おはようございます");
    d.messageDone();
    expect(sent).toContainEqual({ kind: "bubble", text: "おはようございます", final: true });
    expect(lastState()).toBe("speaking");
    vi.advanceTimersByTime(8000);
    expect(lastState()).toBe("idle");
    d.dispose();
  });

  it("接続の不具合はほかのどの状態より優先し、説明を添える", () => {
    const d = new AvatarDirector();
    d.startTurn(false);
    d.setConnectionError("コアに繋がりません");
    const last = sent[sent.length - 1];
    expect(last).toEqual({ kind: "state", state: "error", detail: "コアに繋がりません" });
    d.setConnectionError(null);
    expect(lastState()).toBe("thinking");
    d.dispose();
  });

  it("同じ状態は送り直さない(窓どうしの通信を減らすため)", () => {
    const d = new AvatarDirector();
    d.setTyping(true);
    const before = sent.length;
    d.setTyping(true);
    d.setTyping(true);
    expect(sent.length).toBe(before);
    d.dispose();
  });

  it("表情は声が無いときだけここから送る(声があるときは話し始めに口パク側が送る)", () => {
    const d = new AvatarDirector();
    d.emotion("joy");
    expect(sent).toContainEqual({ kind: "emotion", emotion: "joy" });
    sent.length = 0;
    d.setVoiceExpected(true);
    d.emotion("sorrow");
    expect(sent.some((c) => c.kind === "emotion")).toBe(false);
    d.dispose();
  });

  it("仕草も声が無いときだけここから送る(声があるときは声の文に付いて届く。ADR 0121)", () => {
    const d = new AvatarDirector();
    d.gesture("bow", "guess");
    expect(sent).toContainEqual({ kind: "gesture", gesture: "bow", source: "guess" });
    sent.length = 0;
    d.setVoiceExpected(true);
    d.gesture("wave", "tag");
    expect(sent.some((c) => c.kind === "gesture")).toBe(false);
    d.dispose();
  });

  it("アバター窓が開き直したら、今の状態と最後の気分を送り直す", () => {
    const d = new AvatarDirector();
    d.mood("drowsy", "neutral", 0.4);
    d.setTyping(true);
    sent.length = 0;
    helloHandler?.();
    expect(lastState()).toBe("listening");
    expect(sent).toContainEqual({ kind: "mood", avatar: "drowsy", face: "neutral", strength: 0.4 });
    d.dispose();
  });

  it("触れ合いの返事: 声が無ければ吹き出し、声で読んだなら吹き出しは出さない。返事待ちは busy", () => {
    const d = new AvatarDirector();
    expect(d.busy).toBe(false);
    d.touchReply("はい、マスター", "fun", false);
    expect(sent).toContainEqual({ kind: "emotion", emotion: "fun" });
    expect(sent).toContainEqual({ kind: "bubble", text: "はい、マスター", final: true });
    sent.length = 0;
    d.touchReply("はい、マスター", null, true);
    expect(sent).toEqual([]);
    d.startTurn(false);
    expect(d.busy).toBe(true);
  });

  it("声かけの吹き出しは、話しかけたら・しばらくたったら消える(ADR 0124)", async () => {
    const { PROACTIVE_BUBBLE_MS } = await import("./avatarDirector");
    const d = new AvatarDirector();
    const shown = () => sent.filter((c) => c.kind === "proactive").at(-1);
    d.proactive({ logId: "p1", say: "おかえりなさいませ" });
    expect(shown()).toEqual({
      kind: "proactive",
      proactive: { logId: "p1", say: "おかえりなさいませ" },
    });
    d.startTurn(true); // マスターが話しかけた
    expect(shown()).toEqual({ kind: "proactive", proactive: null });
    d.proactive({ logId: "p2", say: "少し休みませんか" });
    helloHandler?.(); // アバター窓を開き直したら送り直す
    expect(shown()).toEqual({
      kind: "proactive",
      proactive: { logId: "p2", say: "少し休みませんか" },
    });
    vi.advanceTimersByTime(PROACTIVE_BUBBLE_MS);
    expect(shown()).toEqual({ kind: "proactive", proactive: null });
    d.dispose();
  });

  it("マイクで聞いている間は listening、文字にしている間は thinking。マイクの印と音量を送る(ADR 0125)", () => {
    const d = new AvatarDirector();
    d.audioActivity(true); // エヴァが話している途中に話しかけた
    d.mic({ state: "listening", mode: "hold" });
    expect(lastState()).toBe("listening");
    d.mic({ state: "level", level: 0.6 });
    const mics = sent.filter((c) => c.kind === "mic");
    expect(mics.at(-1)).toEqual({ kind: "mic", state: "listening", level: 0.6 });
    d.audioActivity(false);
    d.mic({ state: "transcribing" });
    expect(lastState()).toBe("thinking");
    d.mic({ state: "idle" });
    expect(lastState()).toBe("idle");
    expect(sent.filter((c) => c.kind === "mic").at(-1)).toEqual({
      kind: "mic",
      state: "idle",
      level: 0,
    });
    d.dispose();
  });
});
