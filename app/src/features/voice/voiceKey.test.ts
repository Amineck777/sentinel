import { describe, expect, it, vi } from "vitest";
import { SHORT_PRESS_MS, VoiceKeyController } from "./voiceKey";

/** コアの代わり: 送った順に記録し、/stt/listen には決めた状態を返す */
function setup(
  listenReply: { state: string; mode?: string | null } = { state: "listening", mode: "hold" },
) {
  const calls: string[] = [];
  let t = 0;
  let stopped = 0;
  const ctl = new VoiceKeyController({
    post: async (path, body) => {
      calls.push(body ? `${path} ${JSON.stringify(body)}` : path);
      return path === "/stt/listen" ? listenReply : null;
    },
    stopVoice: () => {
      stopped += 1;
    },
    now: () => t,
  });
  return {
    ctl,
    calls,
    advance: (ms: number) => {
      t += ms;
    },
    stopped: () => stopped,
  };
}

describe("VoiceKeyController", () => {
  it("長押し: hold で聞き始め、離したら聞き終える。エヴァの声を止める", async () => {
    const s = setup();
    await s.ctl.handle("down");
    s.advance(SHORT_PRESS_MS + 500);
    await s.ctl.handle("up");
    expect(s.calls).toEqual(['/stt/listen {"mode":"hold"}', "/stt/listen/stop"]);
    expect(s.stopped()).toBe(1);
  });

  it("短く押す: toggle に切り替える(黙ったらコアが自動で終える)", async () => {
    const s = setup();
    await s.ctl.handle("down");
    s.advance(100);
    await s.ctl.handle("up");
    expect(s.calls[1]).toBe('/stt/listen/mode {"mode":"toggle"}');
  });

  it("トグルで聞いている途中に押す: 聞き終える。その離しでは何もしない", async () => {
    const s = setup({ state: "listening", mode: "toggle" });
    await s.ctl.handle("down");
    s.advance(50);
    await s.ctl.handle("up");
    expect(s.calls).toEqual(['/stt/listen {"mode":"hold"}', "/stt/listen/stop"]);
  });

  it("キーリピートの down は無視し、押す・離すは順番どおりに送る", async () => {
    const s = setup();
    void s.ctl.handle("down");
    void s.ctl.handle("down");
    await s.ctl.handle("up");
    expect(s.calls).toEqual(['/stt/listen {"mode":"hold"}', '/stt/listen/mode {"mode":"toggle"}']);
  });

  it("失敗しても次の押す・離すは届く", async () => {
    const calls: string[] = [];
    let fail = true;
    const ctl = new VoiceKeyController({
      post: async (path) => {
        calls.push(path);
        if (fail) {
          fail = false;
          throw new Error("マイクがありません");
        }
        return null;
      },
      stopVoice: () => {},
      now: () => 0,
    });
    await expect(ctl.handle("down")).rejects.toThrow("マイク");
    await ctl.handle("up");
    expect(calls).toEqual(["/stt/listen", "/stt/listen/mode"]);
  });
});

describe("pressMicButton と postListen(入力欄のマイクボタン)", () => {
  it("待機中なら声を止めて toggle で聞き始め、会話の ID を添える。聞いている途中なら送る", async () => {
    const { pressMicButton } = await import("./voiceKey");
    const bodies: { url: string; body: unknown }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init: RequestInit) => {
        bodies.push({ url, body: init.body ? JSON.parse(init.body as string) : null });
        return new Response(JSON.stringify({ state: "listening", mode: "toggle" }));
      }),
    );
    const core = { baseUrl: "http://x", token: "t" };
    let stopped = 0;
    await pressMicButton(
      core,
      "idle",
      () => "s-1",
      () => (stopped += 1),
    );
    await pressMicButton(
      core,
      "listening",
      () => "s-1",
      () => (stopped += 1),
    );
    await pressMicButton(
      core,
      "transcribing",
      () => "s-1",
      () => (stopped += 1),
    );
    expect(bodies).toEqual([
      { url: "http://x/v1/stt/listen", body: { mode: "toggle", session_id: "s-1" } },
      { url: "http://x/v1/stt/listen/stop", body: null },
    ]);
    expect(stopped).toBe(1);
    vi.unstubAllGlobals();
  });
});
