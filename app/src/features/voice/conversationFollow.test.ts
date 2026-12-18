import { describe, expect, it } from "vitest";
import { AFTER_MS, ConversationFollower } from "./conversationFollow";

/** 偽の時計と再生の様子で、いつ聞き始めるかを確かめる */
function setup(opts: { voice?: boolean; enabled?: boolean } = {}) {
  let now = 0;
  const timers = new Map<number, { at: number; fn: () => void }>();
  let id = 0;
  let playing = false;
  let listened = 0;
  const f = new ConversationFollower({
    playing: () => playing,
    setTimer: (fn, ms) => {
      timers.set(++id, { at: now + ms, fn });
      return id;
    },
    clearTimer: (i) => {
      timers.delete(i);
    },
  });
  f.configure({
    enabled: opts.enabled ?? true,
    voiceExpected: opts.voice ?? true,
    listen: () => {
      listened += 1;
    },
  });
  const advance = (ms: number) => {
    now += ms;
    for (const [i, t] of [...timers]) {
      if (t.at <= now) {
        timers.delete(i);
        t.fn();
      }
    }
  };
  return {
    f,
    advance,
    setPlaying: (on: boolean) => {
      playing = on;
      f.audio(on);
    },
    listened: () => listened,
  };
}

describe("ConversationFollower(会話モード)", () => {
  it("声の返事: 文字・読み上げ作り終わり・再生停止がそろってから少し待って聞く", () => {
    const s = setup();
    s.f.voiceSent();
    s.setPlaying(true);
    s.f.messageDone();
    s.setPlaying(false); // 文と文のすき間(まだ audio_done が来ていない)
    s.advance(AFTER_MS * 2);
    expect(s.listened()).toBe(0);
    s.setPlaying(true);
    s.f.audioFinished();
    s.setPlaying(false);
    s.advance(AFTER_MS - 1);
    expect(s.listened()).toBe(0);
    s.advance(1);
    expect(s.listened()).toBe(1);
  });

  it("声が出ないとき: 文字が出そろったら聞く。1回だけ", () => {
    const s = setup({ voice: false });
    s.f.voiceSent();
    s.f.messageDone();
    s.advance(AFTER_MS);
    s.f.messageDone();
    s.advance(AFTER_MS);
    expect(s.listened()).toBe(1);
  });

  it("打って送ったターン・オフのとき・取り消したときは聞かない", () => {
    const off = setup({ voice: false, enabled: false });
    off.f.voiceSent();
    off.f.messageDone();
    off.advance(AFTER_MS);
    expect(off.listened()).toBe(0);

    const typed = setup({ voice: false });
    typed.f.messageDone(); // voiceSent なし
    typed.advance(AFTER_MS);
    expect(typed.listened()).toBe(0);

    const cancelled = setup({ voice: false });
    cancelled.f.voiceSent();
    cancelled.f.messageDone();
    cancelled.f.cancel();
    cancelled.advance(AFTER_MS);
    expect(cancelled.listened()).toBe(0);
  });

  it("待っている間に次の声が鳴り始めたら、止まるまで待ち直す", () => {
    const s = setup();
    s.f.voiceSent();
    s.f.messageDone();
    s.f.audioFinished();
    s.advance(AFTER_MS / 2);
    s.setPlaying(true);
    s.advance(AFTER_MS);
    expect(s.listened()).toBe(0);
    s.setPlaying(false);
    s.advance(AFTER_MS);
    expect(s.listened()).toBe(1);
  });
});
