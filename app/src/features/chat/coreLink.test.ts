// コアとのつながりを保つ係(coreLink.ts)のテスト。
// コアの起動が遅れても、つながったらキャラ一覧を読み直すこと(以前は Ctrl+R が要った)を確かめる。
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { CoreInfo } from "../../api/client";
import { CoreLink, coreStateOf, type CoreLinkState } from "./coreLink";

const CORE: CoreInfo = { baseUrl: "http://127.0.0.1:8765", token: "t" };
const TIMING = { retryMs: 3_000, pollMs: 15_000 };
const HEALTH = { llm_reachable: true, active_character: "eva", version: "0.1.0" };
const CHARS = {
  active: "eva",
  characters: [
    { id: "eva", display_name: "エヴァ", valid: true },
    { id: "broken", display_name: "壊れた", valid: false },
  ],
};

/** 偽のコア。up が false の間は、どの呼び出しも「届かない」で失敗する */
function fakeCore() {
  const calls: string[] = [];
  const fake = {
    up: false,
    resolveFails: 0,
    charactersFail: false,
    calls,
    resolve: vi.fn(async () => {
      if (fake.resolveFails > 0) {
        fake.resolveFails--;
        throw new Error("core handshake timeout");
      }
      return CORE;
    }),
    get: async <T>(_core: CoreInfo, path: string): Promise<T> => {
      calls.push(path);
      if (!fake.up) throw new TypeError("Failed to fetch");
      if (path === "/characters") {
        if (fake.charactersFail) throw new Error("キャラを読めません");
        return CHARS as T;
      }
      return HEALTH as T;
    },
  };
  return fake;
}

function start(fake: ReturnType<typeof fakeCore>) {
  let last: CoreLinkState | null = null;
  const link = new CoreLink(fake, (s) => (last = s), TIMING);
  link.start();
  return { link, state: () => last! };
}

describe("CoreLink", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("コアが最初から動いていれば、一覧を読んで ready になる", async () => {
    const fake = fakeCore();
    fake.up = true;
    const { link, state } = start(fake);
    await vi.advanceTimersByTimeAsync(0);
    expect(state().ready).toBe(true);
    expect(state().characters.map((c) => c.id)).toEqual(["eva"]); // 壊れたキャラは出さない
    expect(state().active).toBe("eva");
    expect(coreStateOf(state())).toBe("linked");
    link.stop();
  });

  it("コアの起動が遅れても、つながったら一覧を読み直す(エヴァが消えない)", async () => {
    const fake = fakeCore();
    const { link, state } = start(fake);
    await vi.advanceTimersByTimeAsync(0);
    expect(coreStateOf(state())).toBe("error");
    expect(state().characters).toEqual([]);
    expect(state().ready).toBe(false);

    fake.up = true; // コアが起動した
    await vi.advanceTimersByTimeAsync(TIMING.retryMs);
    expect(coreStateOf(state())).toBe("linked");
    expect(state().ready).toBe(true);
    expect(state().characters.map((c) => c.id)).toEqual(["eva"]);
    link.stop();
  });

  it("health は通るのに一覧だけ失敗したら、ERROR のまま一覧をやり直す", async () => {
    const fake = fakeCore();
    fake.up = true;
    fake.charactersFail = true;
    const { link, state } = start(fake);
    await vi.advanceTimersByTimeAsync(0);
    expect(coreStateOf(state())).toBe("error");
    expect(state().coreError).toBe("キャラを読めません");

    fake.charactersFail = false;
    await vi.advanceTimersByTimeAsync(TIMING.retryMs);
    expect(state().coreError).toBeNull();
    expect(state().ready).toBe(true);
    link.stop();
  });

  it("コアの場所が得られなくても、やり直してつながる", async () => {
    const fake = fakeCore();
    fake.up = true;
    fake.resolveFails = 2;
    const { link, state } = start(fake);
    await vi.advanceTimersByTimeAsync(0);
    expect(state().coreError).toBe("core handshake timeout");
    expect(state().core).toBeNull();

    await vi.advanceTimersByTimeAsync(TIMING.retryMs * 2);
    expect(fake.resolve).toHaveBeenCalledTimes(3);
    expect(state().core).toEqual(CORE);
    expect(state().ready).toBe(true);
    link.stop();
  });

  it("つながった後は health をゆっくり聞き、一覧は読み直さない", async () => {
    const fake = fakeCore();
    fake.up = true;
    const { link } = start(fake);
    await vi.advanceTimersByTimeAsync(0);
    fake.calls.length = 0;

    await vi.advanceTimersByTimeAsync(TIMING.retryMs);
    expect(fake.calls).toEqual([]); // まだ次の回ではない
    await vi.advanceTimersByTimeAsync(TIMING.pollMs - TIMING.retryMs);
    expect(fake.calls).toEqual(["/system/health"]);
    link.stop();
  });

  it("コアが落ちて戻ったら、一覧を読み直す", async () => {
    const fake = fakeCore();
    fake.up = true;
    const { link, state } = start(fake);
    await vi.advanceTimersByTimeAsync(0);

    fake.up = false; // コアが落ちた
    await vi.advanceTimersByTimeAsync(TIMING.pollMs);
    expect(coreStateOf(state())).toBe("error");
    expect(state().characters.map((c) => c.id)).toEqual(["eva"]); // 落ちている間も一覧は消さない

    fake.up = true;
    fake.calls.length = 0;
    await vi.advanceTimersByTimeAsync(TIMING.retryMs); // 戻るまでは短い間隔で聞く
    expect(fake.calls).toEqual(["/system/health", "/characters"]);
    expect(coreStateOf(state())).toBe("linked");
    link.stop();
  });

  it("止めた後は呼ばず、状態も変えない", async () => {
    const fake = fakeCore();
    const onChange = vi.fn();
    const link = new CoreLink(fake, onChange, TIMING);
    link.start();
    await vi.advanceTimersByTimeAsync(0);
    link.stop();
    const n = onChange.mock.calls.length;
    fake.calls.length = 0;
    fake.up = true;
    await vi.advanceTimersByTimeAsync(TIMING.pollMs * 3);
    expect(fake.calls).toEqual([]);
    expect(onChange).toHaveBeenCalledTimes(n);
  });

  it("切り替えたキャラを覚える", async () => {
    const fake = fakeCore();
    fake.up = true;
    const { link, state } = start(fake);
    await vi.advanceTimersByTimeAsync(0);
    link.setActive("none");
    expect(state().active).toBe("none");
    link.stop();
  });
});
