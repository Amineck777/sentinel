/**
 * 起動画面(ADR 0127)の「今なにを見せるか」を決める係。React も時計も知らない(テストしやすくするため)。
 *
 * 画面(SplashApp)は 0.3 秒ごとにコアの GET /v1/system/startup を聞き、その答えと経過時間をここへ渡す。
 * ここは次のどれかを返す:
 *  - waiting   … まだ待つ。段階の印・メッセージ・進み具合を出す
 *  - finishing … 準備ができた(または待つのをやめる)。「準備ができました」を出してフェードする
 *  - failed    … コアが起きない。赤にして「もう一度 / 詳しく見る / 閉じる」を出す
 * 待ち方の秒数(先に開く・自動で開く・最短表示)はコアの config から届く。コアにつながる前は既定値を使う。
 */

export type StageId = "core" | "memory" | "eva";
export type StageState = "waiting" | "running" | "ok" | "skipped" | "failed";

/** コアの GET /v1/system/startup の答え(core/sentinel_core/startup.py の status()) */
export type StartupStatus = {
  stages: { id: StageId; state: StageState; detail: string }[];
  done: boolean;
  warmup: boolean;
  elapsed_sec: number;
  timing: { offer_skip_after_sec: number; open_after_sec: number; min_show_sec: number };
};

/** 画面の段階の印: まだ / 進行中(点滅)/ 済み / 飛ばした / 失敗 */
export type Mark = "waiting" | "on" | "ok" | "skip" | "ng";

export type SplashInput = {
  /** 最後に読めた答え。まだ一度もコアに届いていなければ null */
  status: StartupStatus | null;
  /** 起動画面を出してからの時間 */
  elapsedMs: number;
  /** すべての段階が済んでからの時間(まだなら null) */
  doneForMs: number | null;
  /** コアが起きないと見なすまでの時間(配布版 30 秒、開発中 90 秒) */
  coreTimeoutMs: number;
};

export type SplashView = {
  phase: "waiting" | "finishing" | "failed";
  marks: Record<StageId, Mark>;
  message: string;
  sub: string;
  /** 真ん中のリングの伸び具合 0〜1 */
  progress: number;
  /** 「先に開く」ボタンを出すか */
  offerSkip: boolean;
};

/** コアにつながる前に使う待ち方(config の既定と同じ。core/sentinel_core/settings.py の startup 節) */
export const DEFAULT_TIMING: StartupStatus["timing"] = {
  offer_skip_after_sec: 20,
  open_after_sec: 40,
  min_show_sec: 1.2,
};

/** 配布版でコアが起きないと見なすまで。開発中はコアを手で起動するので長めにする */
export const CORE_TIMEOUT_MS = { release: 30_000, dev: 90_000 } as const;

/** 「まだ応答がありません…」を出すまで */
const SLOW_CORE_MS = 8_000;
/** エヴァを飛ばした・失敗したときに、理由を読めるよう待つ時間 */
const READ_REASON_MS = 2_000;

const MESSAGES: Record<StageId, string> = {
  core: "コアを起動しています…",
  memory: "記憶を読み込んでいます…",
  eva: "エヴァを起こしています…",
};

function markOf(state: StageState): Mark {
  switch (state) {
    case "running":
      return "on";
    case "ok":
      return "ok";
    case "skipped":
      return "skip";
    case "failed":
      return "ng";
    default:
      return "waiting";
  }
}

export function decide(input: SplashInput): SplashView {
  const { status, elapsedMs, doneForMs, coreTimeoutMs } = input;

  // --- まだコアに届いていない ---
  if (!status) {
    if (elapsedMs >= coreTimeoutMs) {
      return {
        phase: "failed",
        marks: { core: "ng", memory: "waiting", eva: "waiting" },
        message: "コアを起動できませんでした",
        sub: "「詳しく見る」で理由を確かめられます",
        progress: 0.08,
        offerSkip: false,
      };
    }
    return {
      phase: "waiting",
      marks: { core: "on", memory: "waiting", eva: "waiting" },
      message: MESSAGES.core,
      sub: elapsedMs >= SLOW_CORE_MS ? "まだ応答がありません…" : "",
      progress: 0.08,
      offerSkip: false,
    };
  }

  const timing = status.timing ?? DEFAULT_TIMING;
  const byId = Object.fromEntries(status.stages.map((s) => [s.id, s])) as Partial<
    Record<StageId, StartupStatus["stages"][number]>
  >;
  const marks: Record<StageId, Mark> = {
    core: markOf(byId.core?.state ?? "ok"),
    memory: markOf(byId.memory?.state ?? "waiting"),
    eva: markOf(byId.eva?.state ?? "waiting"),
  };
  const eva = byId.eva;
  const evaDetail = eva?.detail ?? "";

  // --- すべて済んだ ---
  if (status.done) {
    const evaOk = eva?.state === "ok";
    // 理由のある「飛ばした・失敗」は、読めるよう少し置いてから開く(先読みオフは理由を見せなくてよい)
    const hasReason = !evaOk && evaDetail !== "" && evaDetail !== "先読みはオフです";
    const ready = elapsedMs >= timing.min_show_sec * 1000;
    const readFor = hasReason ? READ_REASON_MS : 0;
    if (ready && (doneForMs ?? 0) >= readFor) {
      return {
        phase: "finishing",
        marks,
        message: evaOk || !hasReason ? "準備ができました" : "このまま開きます",
        sub: hasReason ? evaDetail : "",
        progress: 1,
        offerSkip: false,
      };
    }
    // 早すぎる(チラつき防止)・理由を読ませている間は、そのまま待つ
    return {
      phase: "waiting",
      marks,
      message: hasReason ? evaDetail : MESSAGES.eva,
      sub: hasReason ? "開いて待ちます。準備ができたら話せます" : "",
      progress: hasReason ? 0.9 : 1,
      offerSkip: false,
    };
  }

  // --- 待つのをやめる時間 ---
  if (elapsedMs >= timing.open_after_sec * 1000) {
    return {
      phase: "finishing",
      marks,
      message: "先に開きます",
      sub: "準備は裏で続けます",
      progress: 1,
      offerSkip: false,
    };
  }

  // --- まだ途中 ---
  const current: StageId = marks.memory === "ok" ? "eva" : "memory";
  let progress = marks.memory === "ok" ? 0.55 : 0.33;
  if (current === "eva") {
    // エヴァの段階は中身の割合が分からないので、時間でゆっくり伸ばす(先に開く時間で 9 割)
    const span = timing.offer_skip_after_sec * 1000;
    progress = 0.55 + 0.35 * Math.min(elapsedMs / span, 1);
  }
  const offerSkip = elapsedMs >= timing.offer_skip_after_sec * 1000;
  return {
    phase: "waiting",
    marks,
    message: MESSAGES[current],
    sub: offerSkip ? "いつもより時間がかかっています" : current === "eva" ? evaDetail : "",
    progress,
    offerSkip,
  };
}
