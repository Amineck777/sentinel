/**
 * 起動画面(ADR 0127)。アプリを起動してから、コアとつながりエヴァの先読みが済むまでの間に出す。
 *
 * 0.3 秒ごとにコアの GET /v1/system/startup を聞き、何を見せるかは splashFlow.ts の decide() に任せる。
 * 準備ができたら「準備ができました」→ 0.7 秒光らせてから 0.5 秒でフェード → Rust の splash_done を呼ぶ
 * (Rust が起動画面を閉じ、アバターとチャットを出す。src-tauri/src/splash.rs)。
 * Esc か「先に開く」で、いつでも待つのをやめられる。
 */
import { useCallback, useEffect, useState } from "react";
import { api, tryCoreInfo } from "../../api/client";
import { Rings } from "./Rings";
import {
  CORE_TIMEOUT_MS,
  decide,
  type Mark,
  type SplashView,
  type StageId,
  type StartupStatus,
} from "./splashFlow";

/** コアへ聞きに行く間隔 */
const POLL_MS = 300;
/** 「準備ができました」を見せてからフェードを始めるまで */
const GLOW_MS = 700;
/** フェードの長さ(splash.css の .splash の transition と同じ) */
const FADE_MS = 500;

const STEP_LABELS: Record<StageId, string> = { core: "コア起動", memory: "記憶", eva: "エヴァ" };

const isTauri = () => "__TAURI_INTERNALS__" in window;

/** Rust のコマンドを呼ぶ。ブラウザ開発(Tauri が無い)では何もしない */
async function call<T>(cmd: string): Promise<T | null> {
  if (!isTauri()) return null;
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<T>(cmd);
}

/** コアに1回だけ聞く。届かなければ null(まだ起きていない) */
async function fetchStartup(): Promise<StartupStatus | null> {
  try {
    const core = await tryCoreInfo();
    if (!core) return null;
    return await api<StartupStatus>(core, "/system/startup");
  } catch {
    return null;
  }
}

/** 「先に開く」「時間切れ」など、決まりとは別に閉じるときの表示 */
type Closing = { message: string; sub: string };

export function SplashApp() {
  // 起動画面を出した時刻と、すべての段階が済んだ時刻(「もう一度」で出し直す)
  const [startedAt, setStartedAt] = useState(() => performance.now());
  const [doneAt, setDoneAt] = useState<number | null>(null);
  const [status, setStatus] = useState<StartupStatus | null>(null);
  const [now, setNow] = useState(() => performance.now());
  const [closing, setClosing] = useState<Closing | null>(null);
  const [gone, setGone] = useState(false);
  const [log, setLog] = useState<string[] | null>(null);
  const [attempt, setAttempt] = useState(0);

  const elapsedMs = now - startedAt;
  const view: SplashView = decide({
    status,
    elapsedMs,
    doneForMs: doneAt === null ? null : now - doneAt,
    coreTimeoutMs: import.meta.env.DEV ? CORE_TIMEOUT_MS.dev : CORE_TIMEOUT_MS.release,
  });
  const finishing = closing !== null || view.phase === "finishing";
  const failed = !finishing && view.phase === "failed";

  // --- コアへ聞きに行く(閉じ始めた・失敗したら止める) ---
  useEffect(() => {
    if (finishing || failed) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      const got = await fetchStartup();
      if (!alive) return;
      // 一度届いたあとに届かなくなっても(一瞬の取りこぼし)、最後の答えを残す
      if (got) {
        setStatus(got);
        // 済んだ時刻は最初の1回だけ覚える(理由を読ませる時間をここから数える)
        if (got.done) setDoneAt((d) => d ?? performance.now());
      }
      setNow(performance.now());
      timer = setTimeout(() => void tick(), POLL_MS);
    };
    void tick();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [finishing, failed, attempt]);

  // --- 閉じる: 光らせて → フェード → Rust にアバターとチャットを出してもらう ---
  useEffect(() => {
    if (!finishing) return;
    const fade = setTimeout(() => setGone(true), GLOW_MS);
    const done = setTimeout(() => void call("splash_done"), GLOW_MS + FADE_MS);
    return () => {
      clearTimeout(fade);
      clearTimeout(done);
    };
  }, [finishing]);

  const openNow = useCallback(() => {
    setClosing((c) => c ?? { message: "先に開きます", sub: "準備は裏で続けます" });
  }, []);

  // Esc でいつでも先に開く(失敗の表示中は「閉じる」と紛れないよう、効かせない)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !failed) openNow();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [failed, openNow]);

  const retry = async () => {
    setLog(null);
    await call("splash_retry"); // 配布版はコアを起動し直す。開発中は何もしない(待ち直すだけ)
    setStartedAt(performance.now());
    setDoneAt(null);
    setStatus(null);
    setNow(performance.now());
    setAttempt((n) => n + 1);
  };

  const showLog = async () => {
    const lines = await call<string[]>("core_log_tail");
    setLog(
      lines && lines.length > 0
        ? lines
        : import.meta.env.DEV
          ? ["開発中はコアを別に起動します。", "core\\.venv\\Scripts\\python.exe scripts\\dev.py"]
          : ["コアからの出力がありません。"],
    );
  };

  const message = closing?.message ?? view.message;
  const sub = closing?.sub ?? view.sub;
  const progress = finishing ? 1 : view.progress;
  const cls = [
    "splash",
    finishing && "splash--done",
    gone && "splash--gone",
    failed && "splash--failed",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={cls}>
      <Rings progress={progress} />
      <div className="splash__center">
        <div className="splash__logo">E.V.A.</div>
      </div>
      {log && <pre className="splash__log">{log.join("\n")}</pre>}
      <div className="splash__status" role="status" aria-live="polite">
        <div className="splash__msg">{message}</div>
        <div className="splash__sub">{sub}</div>
        <div className="splash__steps">
          {(Object.keys(STEP_LABELS) as StageId[]).map((id) => (
            <span key={id} className={markClass(view.marks[id])}>
              {STEP_LABELS[id]}
            </span>
          ))}
        </div>
        {failed && (
          <div className="splash__acts">
            <button onClick={() => void retry()}>もう一度</button>
            <button onClick={() => void (log ? setLog(null) : showLog())}>
              {log ? "詳しくを閉じる" : "詳しく見る"}
            </button>
            <button onClick={() => void call("splash_quit")}>閉じる</button>
          </div>
        )}
        {!failed && !finishing && view.offerSkip && (
          <div className="splash__acts">
            <button onClick={openNow}>先に開く</button>
          </div>
        )}
      </div>
    </div>
  );
}

function markClass(m: Mark): string {
  return m === "waiting" ? "" : m;
}
