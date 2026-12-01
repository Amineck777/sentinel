import type { CoreInfo } from "../../api/client";
import type { Character, Health } from "./types";

/**
 * コアとのつながりを保つ係(React を知らない)。useCore はこれを包むだけ。
 *
 * 以前は、起動時に1回だけキャラ一覧(/characters)を読んでいた。コアの起動が遅れてその1回が失敗すると、
 * 後でコアがつながっても CORE ERROR のまま一覧が空(エヴァが消える)になり、Ctrl+R するしかなかった。
 * 今は次の順で繰り返し、つながったら一覧を読み直す。
 *
 *  1. コアの場所(ポートとトークン)を得る。失敗したら少し待ってやり直す
 *  2. health を聞く。届かなければ「コアに届かない」にして、少し待ってやり直す
 *  3. まだ一覧を読んでいない・コアに届かない状態から戻ったときは、一覧を読み直す
 *  4. 一覧を読めたら ready。以後は health をゆっくり聞く
 */

export type CoreLinkState = {
  core: CoreInfo | null;
  /** コアの場所が得られない・一覧が読めないときの説明。読めたら null に戻る */
  coreError: string | null;
  health: Health | null;
  /** health がコアに届かなかった(CORE を ERROR 表示に) */
  healthFailed: boolean;
  characters: Character[];
  active: string;
  /** キャラ一覧(と前回のキャラ)を読み終えたか。起動時の挨拶はこの後に行う */
  ready: boolean;
};

export type CoreLinkDeps = {
  /** コアの場所を得る(Tauri なら handshake、ブラウザ開発なら環境変数) */
  resolve: () => Promise<CoreInfo>;
  /** コアの API を GET で呼ぶ(api/client.ts の api) */
  get: <T>(core: CoreInfo, path: string) => Promise<T>;
};

export type CoreLinkTiming = {
  /** つながるまで(一覧を読めるまで)の間隔 */
  retryMs: number;
  /** つながった後の health の間隔(LLM の後からの起動・停止に表示を追従させる) */
  pollMs: number;
};

export const DEFAULT_TIMING: CoreLinkTiming = { retryMs: 3_000, pollMs: 15_000 };

export const INITIAL_STATE: CoreLinkState = {
  core: null,
  coreError: null,
  health: null,
  healthFailed: false,
  characters: [],
  active: "none",
  ready: false,
};

export function coreStateOf(s: CoreLinkState): "error" | "linked" | "connecting" {
  return s.coreError || s.healthFailed ? "error" : s.core ? "linked" : "connecting";
}

export class CoreLink {
  private state: CoreLinkState = INITIAL_STATE;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private stopped = false;
  // 一覧を読み直すか(最初と、コアに届かない状態から戻ったとき)
  private needCharacters = true;

  constructor(
    private readonly deps: CoreLinkDeps,
    private readonly onChange: (s: CoreLinkState) => void,
    private readonly timing: CoreLinkTiming = DEFAULT_TIMING,
  ) {}

  start(): void {
    this.stopped = false;
    void this.step();
  }

  /** 止める。待っている次の回は取り消し、途中の返事は捨てる */
  stop(): void {
    this.stopped = true;
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }

  /** キャラを切り替えた(コアへの POST は呼ぶ側) */
  setActive(id: string): void {
    this.set({ active: id });
  }

  private set(patch: Partial<CoreLinkState>): void {
    if (this.stopped) return;
    this.state = { ...this.state, ...patch };
    this.onChange(this.state);
  }

  private schedule(): void {
    if (this.stopped) return;
    const ms = this.state.ready && !this.needCharacters ? this.timing.pollMs : this.timing.retryMs;
    this.timer = setTimeout(() => void this.step(), ms);
  }

  private async step(): Promise<void> {
    this.timer = null;
    await this.tryOnce();
    this.schedule();
  }

  private async tryOnce(): Promise<void> {
    let core = this.state.core;
    if (!core) {
      try {
        core = await this.deps.resolve();
      } catch (e) {
        this.set({ coreError: messageOf(e) });
        return;
      }
      if (this.stopped) return;
      this.set({ core, coreError: null });
    }

    try {
      const health = await this.deps.get<Health>(core, "/system/health");
      this.set({ health, healthFailed: false });
    } catch {
      this.set({ health: null, healthFailed: true }); // コア自体に届かない
      this.needCharacters = true; // 戻ったら一覧を読み直す(コアが再起動したかもしれない)
      return;
    }

    if (!this.needCharacters || this.stopped) return;
    try {
      const cs = await this.deps.get<{ active: string | null; characters: Character[] }>(
        core,
        "/characters",
      );
      if (this.stopped) return;
      this.needCharacters = false;
      this.set({
        characters: cs.characters.filter((x) => x.valid),
        active: cs.active ?? "none",
        ready: true,
        coreError: null,
      });
    } catch (e) {
      this.set({ coreError: messageOf(e) });
    }
  }
}

function messageOf(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}
