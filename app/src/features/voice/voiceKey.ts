import { useEffect, useState } from "react";
import { api, type CoreInfo } from "../../api/client";
import { isTauri } from "../settings/shellSettings";

/**
 * 声で話すキー(既定 Alt+Q)の押す・離すを、コアの「聞く」API に変える(ADR 0125 PR3)。
 *
 * シェル(Rust の voice_key.rs)はキーの押す/離すを "voice-key" イベントで送るだけ。
 * 押した時点では「長押し」か「短く押した」か分からないので、
 *   - 押した: エヴァの声を止め、まず hold(離したら終わる)で聞き始める
 *   - 離した: 押していた時間が SHORT_PRESS_MS 未満なら toggle に切り替える
 *             (黙ったら自動で終わる。もう一度押せば終わる)。長ければそこで聞き終える
 *   - toggle で聞いている途中に押した: 聞き終える(送る)
 * 録音・判定はコアが行う。画面は API を呼ぶだけ。
 */
export const VOICE_KEY_EVENT = "voice-key";
/** これより短く押して離したら「短く押した」(トグル)とみなす */
export const SHORT_PRESS_MS = 400;

type ListenStatus = { state: string; mode?: string | null };

export type VoiceKeyDeps = {
  /** コアへ POST する(path は /stt/listen など) */
  post: (path: string, body?: unknown) => Promise<ListenStatus | null>;
  /** エヴァの読み上げを止める(画面側の再生) */
  stopVoice: () => void;
  now: () => number;
};

export class VoiceKeyController {
  private pressedAt: number | null = null;
  /** 押したときに「聞き終える」操作をした(その離しでは何もしない) */
  private stoppedOnPress = false;

  /** 押す・離すを順番どおりにコアへ送るための列(素早く離すと「離した」が先に届きかねない) */
  private queue: Promise<void> = Promise.resolve();

  constructor(private deps: VoiceKeyDeps) {}

  /** シェルからの "down" / "up" を1つずつ順に処理する。失敗はこの呼び出しの Promise に出る */
  handle(kind: string): Promise<void> {
    const next = this.queue.then(() => (kind === "down" ? this.down() : this.up()));
    this.queue = next.catch(() => undefined); // 1回の失敗で列を止めない
    return next;
  }

  async down(): Promise<void> {
    if (this.pressedAt !== null) return; // キーリピートの2回目以降は無視
    this.pressedAt = this.deps.now();
    this.stoppedOnPress = false;
    this.deps.stopVoice(); // 話しかけたらエヴァは黙る(コアも残りの読み上げを捨てる)
    const st = await this.deps.post("/stt/listen", { mode: "hold" });
    // すでにトグルで聞いていた → この押しは「話し終わった」の合図
    if (st && st.state === "listening" && st.mode === "toggle") {
      this.stoppedOnPress = true;
      await this.deps.post("/stt/listen/stop");
    }
  }

  async up(): Promise<void> {
    if (this.pressedAt === null) return;
    const held = this.deps.now() - this.pressedAt;
    this.pressedAt = null;
    if (this.stoppedOnPress) return;
    if (held < SHORT_PRESS_MS) {
      await this.deps.post("/stt/listen/mode", { mode: "toggle" });
    } else {
      await this.deps.post("/stt/listen/stop");
    }
  }
}

/**
 * コアへ POST する。聞き始め(/stt/listen)には、画面が今使っている会話の ID を添える
 * (声の返事を、入力欄から送ったときと同じ会話に続けるため。ADR 0125 PR4)
 */
export function postListen(core: CoreInfo, sessionId: () => string | null) {
  return (path: string, body?: unknown) =>
    api<ListenStatus>(core, path, {
      method: "POST",
      body:
        body === undefined
          ? undefined
          : JSON.stringify(
              path === "/stt/listen" ? { ...(body as object), session_id: sessionId() } : body,
            ),
    });
}

/**
 * マイクボタン(入力欄・アバターのメニュー)を押した: 待機中なら聞き始め(黙ったら送る)、
 * 聞いている途中なら聞き終えて送る。文字にしている最中は何もしない
 */
export async function pressMicButton(
  core: CoreInfo,
  micState: "idle" | "listening" | "transcribing",
  sessionId: () => string | null,
  stopVoice: () => void,
): Promise<void> {
  const post = postListen(core, sessionId);
  if (micState === "listening") {
    await post("/stt/listen/stop");
  } else if (micState === "idle") {
    stopVoice();
    await post("/stt/listen", { mode: "toggle" });
  }
}

/** シェルのキーをコアへつなぐ。Tauri の外(ブラウザ開発)では何もしない。 */
export function useVoiceKey(
  core: CoreInfo | null,
  stopVoice: () => void,
  sessionId: () => string | null,
): string | null {
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!core || !isTauri()) return;
    const ctl = new VoiceKeyController({
      post: postListen(core, sessionId),
      stopVoice,
      now: () => performance.now(),
    });
    const run = (p: Promise<void>) =>
      p.then(
        () => setError(null),
        // マイクが無い・STT が入っていないなど。画面の上に出す(キーは押せたまま)
        (e: unknown) => setError(e instanceof Error ? e.message : String(e)),
      );
    let unlisten: (() => void) | undefined;
    let cancelled = false;
    void import("@tauri-apps/api/event").then(({ listen }) =>
      listen<string>(VOICE_KEY_EVENT, (ev) => {
        void run(ctl.handle(ev.payload));
      }).then((u) => {
        if (cancelled) u();
        else unlisten = u;
      }),
    );
    return () => {
      cancelled = true;
      unlisten?.();
    };
  }, [core, stopVoice, sessionId]);
  return error;
}
