import { describe, expect, it, vi } from "vitest";
import { MIC_IDLE, micAvailable, nextMic, onStt, publishStt, type SttStatus } from "./voiceInput";

describe("nextMic(コアの stt の知らせ → 入力欄・アバターのマイクの様子)", () => {
  it("聞き始め → 音量 → 文字にしている → 待機", () => {
    let v = nextMic(MIC_IDLE, { state: "listening", mode: "hold" });
    expect(v).toEqual({ state: "listening", mode: "hold", level: 0, test: false });
    v = nextMic(v, { state: "level", level: 0.4 });
    expect(v.level).toBe(0.4);
    v = nextMic(v, { state: "transcribing" });
    expect(v.state).toBe("transcribing");
    // 文字にしている最中に遅れて届いた音量は無視する
    expect(nextMic(v, { state: "level", level: 0.9 })).toBe(v);
    expect(nextMic(v, { state: "text", text: "おはよう" })).toBe(v);
    expect(nextMic(v, { state: "idle" })).toEqual(MIC_IDLE);
  });

  it("マイクテストの回は test が付く", () => {
    expect(nextMic(MIC_IDLE, { state: "listening", mode: "toggle", test: true }).test).toBe(true);
  });
});

describe("publishStt / onStt", () => {
  it("受け取る側が全部に配り、外したら届かない", () => {
    const a = vi.fn();
    const off = onStt(a);
    publishStt({ state: "idle" });
    off();
    publishStt({ state: "idle" });
    expect(a).toHaveBeenCalledTimes(1);
  });
});

describe("micAvailable(マイクボタンを出すか)", () => {
  const base: SttStatus = {
    engine: "sherpa-onnx",
    model: "qwen3-asr-0.6b",
    installed: true,
    loaded: false,
    state: "idle",
    mode: null,
    settings: { enabled: true, confirm: false, conversation: false, mic_device: null },
  };
  it("モデルがあって歯車でオンなら出す。どれか欠けたら出さない", () => {
    expect(micAvailable(base)).toBe(true);
    expect(micAvailable({ ...base, installed: false })).toBe(false);
    expect(micAvailable({ ...base, engine: null })).toBe(false);
    expect(micAvailable({ ...base, settings: { ...base.settings, enabled: false } })).toBe(false);
    expect(micAvailable(null)).toBe(false);
  });
});
