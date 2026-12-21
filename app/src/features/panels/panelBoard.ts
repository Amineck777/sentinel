/**
 * アバター窓の浮かぶパネル(ADR 0128 PR4)の「いまどれを出すか」を決める係。React を知らない。
 *
 * パネルは3種類で、一度に1枚だけ出す(設計 ⑥):
 *   - search … 調べもの。「調べています」→ 終わったら出典の一覧
 *   - tool   … 道具を使った結果(「『買い物』というメモを作ります ✓」)
 *   - timer  … 動いているタイマーの残り時間
 *
 * 決まり:
 *   - 調べもの・道具の結果は「いまの出来事」なので、新しいものが前のものを置きかえる。
 *     しばらくたつと消える(SHOW_MS)
 *   - タイマーは時間が来るまで続くので、出来事のパネルが無い間だけ出す(いちばん早く鳴るもの)
 *   - 時間はみな「ミリ秒の時刻(Date.now())」で持つ。チャット窓とアバター窓は同じ PC の時計
 *
 * チャット窓(AvatarDirector)が持ち、変わったら current() をアバター窓へ送る。
 */

/** 出典1件(パネルには題とサイト名だけ出す。押すとブラウザで開く) */
export type PanelSource = { n: number; title: string; domain: string; url: string };

export type AvatarPanel =
  | {
      type: "search";
      /** 調べものの id(コアの tool_id)。終わり・出典を同じパネルに足すのに使う */
      id: string;
      /** 検索語。マスターが渡した URL を読んだときは null で、url が入る */
      query: string | null;
      url: string | null;
      state: "searching" | "done" | "error";
      sources: PanelSource[];
    }
  | { type: "tool"; id: string; what: string; ok: boolean }
  | { type: "timer"; id: string; label: string; dueAt: number };

/** 出来事のパネルを出しておく長さ(ミリ秒) */
export const SHOW_MS = {
  /** 調べている最中。終わりの知らせが来なくても、これで消す(コアが落ちたときなど) */
  searching: 60_000,
  /** 調べ終わって出典を出している間 */
  searchDone: 20_000,
  /** 道具の結果・調べものの失敗 */
  tool: 10_000,
} as const;

/** 時間が来たのに timer_done が届かないタイマー(歯車で止めたなど)を捨てるまでの余裕 */
export const TIMER_GRACE_MS = 5_000;

type Event = { panel: Extract<AvatarPanel, { type: "search" | "tool" }>; until: number };

export class PanelBoard {
  private event: Event | null = null;
  private timers = new Map<string, Extract<AvatarPanel, { type: "timer" }>>();

  /** 調べものを始めた */
  searchStarted(id: string, query: string | null, url: string | null, now: number): void {
    this.event = {
      panel: { type: "search", id, query, url, state: "searching", sources: [] },
      until: now + SHOW_MS.searching,
    };
  }

  /** 調べものが終わった(出典は sources で後から足す) */
  searchFinished(id: string, ok: boolean, now: number): void {
    const p = this.event?.panel;
    if (p?.type !== "search" || p.id !== id) return; // もう別のパネルに置きかわった
    this.event = {
      panel: { ...p, state: ok ? "done" : "error" },
      until: now + (ok ? SHOW_MS.searchDone : SHOW_MS.tool),
    };
  }

  /** 返事の出典が届いた。同じ調べもののパネルが出ていれば一覧を入れる */
  sources(id: string, sources: PanelSource[], now: number): void {
    const p = this.event?.panel;
    if (p?.type !== "search" || p.id !== id) return;
    this.event = {
      panel: { ...p, state: "done", sources: sources.slice(0, 5) }, // 窓が小さいので5件まで
      until: now + SHOW_MS.searchDone,
    };
  }

  /** 道具を使った。タイマーなら timer も入る(残り時間を数え始める) */
  toolResult(
    what: string,
    ok: boolean,
    timer: { id: string; label: string; seconds: number } | null,
    now: number,
  ): void {
    if (timer) {
      // タイマーをかけた知らせは、そのままタイマーのパネルとして出す(道具の結果の札は重ねない)
      this.timers.set(timer.id, {
        type: "timer",
        id: timer.id,
        label: timer.label,
        dueAt: now + timer.seconds * 1000,
      });
      if (this.event?.panel.type === "tool") this.event = null;
      return;
    }
    this.event = {
      panel: { type: "tool", id: `tool-${now}`, what, ok },
      until: now + SHOW_MS.tool,
    };
  }

  /** タイマーが鳴った(timer_done) */
  timerDone(id: string): void {
    this.timers.delete(id);
  }

  /** パネルを閉じる(× を押した)。タイマーのパネルを閉じたら、そのタイマーはもう出さない */
  dismiss(panelId: string): void {
    if (this.event?.panel.id === panelId) this.event = null;
    this.timers.delete(panelId);
  }

  /** いま出すパネル。無ければ null */
  current(now: number): AvatarPanel | null {
    if (this.event && this.event.until <= now) this.event = null;
    for (const [id, t] of this.timers) {
      if (t.dueAt + TIMER_GRACE_MS <= now) this.timers.delete(id);
    }
    if (this.event) return this.event.panel;
    let soonest: Extract<AvatarPanel, { type: "timer" }> | null = null;
    for (const t of this.timers.values()) {
      if (!soonest || t.dueAt < soonest.dueAt) soonest = t;
    }
    return soonest;
  }

  /** 次に出すものが変わりうる時刻(出来事が消える・タイマーを捨てる)。無ければ null */
  nextChangeAt(): number | null {
    const times: number[] = [];
    if (this.event) times.push(this.event.until);
    for (const t of this.timers.values()) times.push(t.dueAt + TIMER_GRACE_MS);
    return times.length ? Math.min(...times) : null;
  }
}

/** タイマーの残りを「3:05」「1:02:03」の形にする。過ぎていたら 0:00 */
export function formatLeft(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const ss = String(s).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}
