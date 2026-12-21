/**
 * コアAPIクライアント(実装方針 §1/§2)。
 *
 * 接続先の解決:
 *  - Tauri内: Rustの `get_core_info` コマンドをポーリングし、handshake由来の
 *    port/token を取得(sidecar起動完了まで数秒かかるためリトライ)
 *  - ブラウザ開発: 環境変数(既定 http://127.0.0.1:8765 / dev-token)へフォールバック
 *
 * 本格実装ではここを openapi-typescript 生成型に置き換える(仕様 §5.1 generated/)。
 */

import type { CoreEmotion, MoodState } from "../features/avatar/cueChannel";
import type { SourceSet } from "../features/search/sources";
import type { AudioChunk } from "../features/voice/voicePlayer";
import type { SttEvent } from "../features/voice/voiceInput";

export type CoreInfo = { baseUrl: string; token: string };

// WSイベント契約(仕様 §7)。`type` の追加のみ許可(前方互換)。
// 未知の type はハンドラ側で単に無視されるため、ここには既知のもののみ列挙する。
export type StreamEvent =
  | { type: "token"; session_id: string; delta: string }
  | { type: "message_done"; session_id: string; message_id: string }
  | { type: "notice"; level: "info" | "warn" | "error"; text: string }
  // 返答の読み上げ(仕様 §18.4)。文ごとに1つ。turn が新しくなったら前のターンの音声は捨てる
  | ({ type: "audio_chunk"; session_id: string } & AudioChunk)
  | { type: "audio_done"; session_id: string; turn: number }
  // 文ごとの表情(アバター用)。変わったときだけ届く
  | { type: "emotion"; session_id: string; emotion: CoreEmotion }
  // 文ごとの仕草(ADR 0121)。仕草のある文だけ届く。声があるときは audio_chunk の gesture で動く
  | { type: "gesture"; session_id: string; gesture: string; source: "tag" | "guess" }
  // 疑似感情の気分(ADR 0118)。1分ごとと、ターンの始まり・終わりに届く。キャラなしでは届かない
  | {
      type: "mood";
      character_id: string;
      avatar: MoodState | null;
      idle_face: CoreEmotion;
      idle_face_strength: number;
      whisper: boolean;
      speed: number;
      waves: { dominant: string; label: string; bands: Record<string, number> };
    }
  // ネット検索(ADR 0119)。検索を始めた(say は決まった一言)→ 終わった → 返答の出典
  | {
      type: "tool_started";
      session_id: string;
      tool_id: string;
      query: string | null;
      url: string | null;
      say: string;
    }
  | {
      type: "tool_finished";
      session_id: string;
      tool_id: string;
      status: "ok" | "error";
      query: string | null;
      error: string | null;
      count: number;
    }
  | ({ type: "sources"; session_id: string; message_id: string } & SourceSet)
  // 触れ合いの「ときどき LLM の一言」(ADR 0120)。固定のセリフのあとに、間に合えば差し替えとして届く
  | {
      type: "touch_reply";
      session_id: string | null;
      line: string;
      face: CoreEmotion | null;
      spoke: boolean;
    }
  // 承認ゲート(ADR 0123)。書き換える・消す道具の前に、許可を聞くカードを出す
  | {
      type: "approval_required";
      approval_id: string;
      tool_id: string;
      risk: string;
      summary: string;
      say: string; // エヴァのセリフ(「マスター、〜。よろしいでしょうか?」)
      args: Record<string, unknown>;
      args_hash: string; // 許可するときにそのまま返す(中身のすり替えを防ぐ)
      session_id: string | null;
      expires_at: string;
      allow_session: boolean; // 「この会話の間は聞かなくていい」を出すか
      allow_text: boolean; // チャットの「はい」で許可できるか
    }
  | { type: "approval_resolved"; approval_id: string; decision: string }
  // タイマーの時間が来た(ADR 0123 PR5)。決まったセリフ。声で読んだなら spoke=true
  | { type: "timer_done"; timer_id: string; label: string; line: string; spoke: boolean }
  // 道具を使った(ADR 0128 PR4。アバター窓の浮かぶパネル)。what は「何をしたか」の決まった文。
  // 道具の中身(ファイルの本文など)は来ない。タイマーをかけたときだけ timer が入る
  | {
      type: "tool_result";
      session_id: string;
      tool: string;
      what: string;
      ok: boolean;
      timer: { id: string; label: string; seconds: number } | null;
    }
  // エヴァから話しかけた(ADR 0124)。log_id は「あとで」ボタン(PR3)で使う。試しのときは null
  | {
      type: "proactive";
      log_id: string | null;
      trigger: string;
      line: string;
      face: CoreEmotion;
      spoke: boolean;
      session_id: string;
      message_id: string;
      // アバター窓を隠しているときのリマインダー・予定。Windows の通知でも出す
      notify: boolean;
      character_name: string;
    }
  // 声で話す(ADR 0125)。聞き始め → 音量 → 文字にしている → 聞き取った文 → 待機
  | ({ type: "stt" } & SttEvent);

const isTauri = () => "__TAURI_INTERNALS__" in window;

async function tauriCoreInfo(): Promise<CoreInfo> {
  const { invoke } = await import("@tauri-apps/api/core");
  for (let i = 0; i < 40; i++) {
    const info = await invoke<{ port: number; token: string } | null>("get_core_info");
    if (info) return { baseUrl: `http://127.0.0.1:${info.port}`, token: info.token };
    await new Promise((r) => setTimeout(r, 250)); // sidecar起動待ち(最大10秒)
  }
  throw new Error("core handshake timeout");
}

/**
 * コアの場所を1回だけ聞く(待たない)。まだ分からなければ null。
 * 起動画面(ADR 0127)は自分で間隔を決めて何度も聞くので、resolveCore の「最大10秒待つ」を使わない。
 */
export async function tryCoreInfo(): Promise<CoreInfo | null> {
  if (!isTauri()) return resolveCore();
  const { invoke } = await import("@tauri-apps/api/core");
  const info = await invoke<{ port: number; token: string } | null>("get_core_info");
  return info ? { baseUrl: `http://127.0.0.1:${info.port}`, token: info.token } : null;
}

export async function resolveCore(): Promise<CoreInfo> {
  if (isTauri()) return tauriCoreInfo();
  return {
    baseUrl: import.meta.env.VITE_CORE_URL ?? "http://127.0.0.1:8765",
    token: import.meta.env.VITE_CORE_TOKEN ?? "dev-token",
  };
}

/**
 * コアの API を呼ぶ。失敗したら、コアの説明(detail)をそのままエラー文にして投げる。
 *
 * 以前は「500 /path」だけを投げる api() と、記憶の窓用に detail を読む call() の2つがあった
 * (設計の健康診断 2026-11-30 の M2)。どの画面でも「なぜ失敗したか」が日本語で見えるよう、1つにした。
 */
export async function api<T>(core: CoreInfo, path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${core.baseUrl}/v1${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      "X-Sentinel-Token": core.token,
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) throw new Error(await errorText(res, path));
  return res.json() as Promise<T>;
}

/**
 * コアのエラー応答を1つの文にする。
 *  - {detail: "..."}(HTTPException)なら、その文
 *  - {detail: [{msg}]}(入力の検査に落ちた)なら、msg を「 / 」でつないだ文
 *  - 本文が JSON でない(コアが落ちている等)なら、状態コードとパス
 */
export async function errorText(res: Response, path: string): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) {
      return body.detail
        .map((d: { msg?: string }) => (d.msg ?? "").replace(/^Value error, /, ""))
        .join(" / ");
    }
  } catch {
    // 本文が JSON でない
  }
  return `コアがエラーを返しました(${res.status} ${path})`;
}

/** catch した値を画面に出す文にする(Error ならその文、それ以外は文字列にしたもの) */
export function errText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export function openStream(core: CoreInfo, onEvent: (e: StreamEvent) => void): () => void {
  const url = `${core.baseUrl.replace("http", "ws")}/v1/stream?token=${core.token}`;
  let ws: WebSocket | null = null;
  let closed = false;

  const connect = () => {
    ws = new WebSocket(url);
    ws.onmessage = (m) => onEvent(JSON.parse(m.data) as StreamEvent);
    ws.onclose = () => {
      if (!closed) setTimeout(connect, 1000); // 自動再接続(コア再起動に追従)
    };
  };
  connect();
  return () => {
    closed = true;
    ws?.close();
  };
}
