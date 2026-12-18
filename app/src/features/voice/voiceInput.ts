/**
 * 声で話す(ADR 0125 PR4)の画面側の共通部分。
 *
 * コアは聞いている様子を WS の {"type": "stt"} で知らせる。チャット(useChat)がそれを受け取り、
 * ここの publishStt で配る。チャットの入力欄のマイク表示・歯車のマイクテスト・アバターの
 * 「聞いている」姿勢は、それぞれ onStt / useMicView で同じ知らせを見る(WS をいくつも開かない)。
 */
import { useEffect, useState } from "react";
import { api, type CoreInfo } from "../../api/client";

/** コアの stt/listener.py が流す知らせ */
export type SttEvent = {
  state: "listening" | "level" | "transcribing" | "text" | "empty" | "error" | "idle";
  mode?: "toggle" | "hold";
  /** 0〜1。その回で一番大きかった音を 1 とした今の音の大きさ */
  level?: number;
  text?: string;
  raw_text?: string;
  /** text: チャットへ送ったか(false = 送る前に確かめる・マイクテスト) */
  sent?: boolean;
  /** マイクテスト(歯車)の回か */
  test?: boolean;
  session_id?: string;
  /** 会話モードで、エヴァが言い終えたあと画面が自分から聞き始めた回 */
  follow?: boolean;
  stt_ms?: number;
  message?: string;
  reason?: string;
};

/** 入力欄やアバターに出す「いまのマイク」 */
export type MicView = {
  state: "idle" | "listening" | "transcribing";
  mode: "toggle" | "hold" | null;
  level: number;
  test: boolean;
};

export const MIC_IDLE: MicView = { state: "idle", mode: null, level: 0, test: false };

/** 知らせを1つ受けて、次の MicView を決める(テストしやすいよう純粋な関数にしておく) */
export function nextMic(view: MicView, e: SttEvent): MicView {
  switch (e.state) {
    case "listening":
      return { state: "listening", mode: e.mode ?? "toggle", level: 0, test: !!e.test };
    case "level":
      return view.state === "listening" ? { ...view, level: e.level ?? 0 } : view;
    case "transcribing":
      return { ...view, state: "transcribing", level: 0 };
    case "idle":
      return MIC_IDLE;
    default:
      return view; // text / empty / error は様子を変えない(すぐ idle が来る)
  }
}

// ---------- 知らせを配る ----------

const listeners = new Set<(e: SttEvent) => void>();

export function publishStt(e: SttEvent): void {
  for (const cb of listeners) cb(e);
}

export function onStt(cb: (e: SttEvent) => void): () => void {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

/** いまのマイクの様子(聞いている・文字にしている・音量) */
export function useMicView(): MicView {
  const [view, setView] = useState<MicView>(MIC_IDLE);
  useEffect(() => onStt((e) => setView((v) => nextMic(v, e))), []);
  return view;
}

// ---------- コアの「声で話す」の状態 ----------

export type VoiceInputSettings = {
  enabled: boolean;
  confirm: boolean;
  /** 会話モード: 声の返事を言い終えたら続けて聞く */
  conversation: boolean;
  mic_device: number | string | null;
};

export type SttStatus = {
  engine: string | null;
  model: string | null;
  installed: boolean;
  loaded: boolean;
  state: string;
  mode: string | null;
  settings: VoiceInputSettings;
};

/** マイクボタンを出せるか(エンジンがあり、モデルが入っていて、歯車でオン) */
export function micAvailable(st: SttStatus | null): boolean {
  return !!st && !!st.engine && st.installed && st.settings.enabled;
}

/** コアの GET /v1/stt を読む。歯車で変えたら reload で読み直す */
export function useSttStatus(core: CoreInfo | null): {
  status: SttStatus | null;
  reload: () => void;
} {
  const [status, setStatus] = useState<SttStatus | null>(null);
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!core) return;
    let alive = true;
    void api<SttStatus>(core, "/stt")
      .then((s) => alive && setStatus(s))
      .catch(() => alive && setStatus(null)); // 古いコアなど。マイクボタンを出さないだけ
    return () => {
      alive = false;
    };
  }, [core, n]);
  // 歯車(別の部品)で変えたときにも読み直せるよう、知らせで受ける
  useEffect(() => onSettingsChanged(() => setN((x) => x + 1)), []);
  return { status, reload: () => setN((x) => x + 1) };
}

const settingsListeners = new Set<() => void>();

/** 歯車で「声で話す」の値を変えた(マイクボタンの出し入れを読み直させる) */
export function notifyVoiceSettingsChanged(): void {
  for (const cb of settingsListeners) cb();
}

function onSettingsChanged(cb: () => void): () => void {
  settingsListeners.add(cb);
  return () => settingsListeners.delete(cb);
}
