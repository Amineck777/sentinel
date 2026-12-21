/**
 * チャット窓(会話の様子を知っている側)からアバター窓(見せる側)へ、
 * 「いまの状態」「吹き出しの文字」「表情」を知らせる(ADR 0114)。
 *
 * - Tauri: 窓どうしのイベント(emitTo)。アバター窓にコアへの接続権限は要らない
 * - ブラウザ開発: BroadcastChannel(/ と /avatar.html のタブどうし)
 *
 * アバター窓が後から開いた・読み直されたときは hello を送り、チャット窓が今の状態を送り直す。
 */

/**
 * アバターの状態。sleeping(居眠り)・drowsy(うとうと)・excited(高揚)は「待機中の様子」で、
 * アバター窓が自分で決める(居眠りの時間と、コアから届く気分 mood。ADR 0118)。state の合図では送らない
 */
export type AvatarState =
  "idle" | "listening" | "thinking" | "speaking" | "sleeping" | "drowsy" | "excited" | "error";

/** 待機中の様子(気分から決まる状態) */
export type MoodState = "sleeping" | "drowsy" | "excited";
/** チャット窓が state の合図で送る状態 */
export type CueState = Exclude<AvatarState, MoodState>;

/** コアが返す感情の名前(core/sentinel_core/expression.py の EMOTIONS) */
export type CoreEmotion = "neutral" | "joy" | "fun" | "sorrow" | "angry" | "surprised";

export type AvatarCue =
  | { kind: "state"; state: CueState; detail?: string }
  /** 声なしで返事を見せる吹き出し。final になったら数秒後に消える */
  | { kind: "bubble"; text: string; final: boolean }
  | { kind: "emotion"; emotion: CoreEmotion }
  /** 小さくうなずく(送信した瞬間の「はい」) */
  | { kind: "nod" }
  /**
   * 会話の仕草(ADR 0121)。gesture は motion/gestures.ts の名前。
   * source: tag = モデルのタグ / guess = 言葉からの推測 / test = 歯車から試す(量と間隔を無視して必ず出す)
   */
  | { kind: "gesture"; gesture: string; source: "tag" | "guess" | "test" }
  /**
   * 疑似感情の気分(ADR 0118)。avatar は待機中の様子(null ならふつうの待機)、
   * face・strength は待機中の顔。会話の出来事ではないので、居眠りの時間は数え直さない
   */
  | { kind: "mood"; avatar: MoodState | null; face: CoreEmotion; strength: number }
  /**
   * 承認のお願い(ADR 0123)。吹き出しにボタンを出す。null なら消す(答えた・時間切れ)。
   * アバター窓はコアへの接続権限を持たないので、答えは sendApprovalAnswer でチャット窓へ返す
   */
  | { kind: "approval"; approval: AvatarApproval | null }
  /**
   * エヴァからの声かけ(ADR 0124)。吹き出しに「返事する」「あとで」を出す。null なら消す
   * (答えた・話しかけた・しばらくたった)。答えは sendProactiveAnswer でチャット窓へ返す
   */
  | { kind: "proactive"; proactive: AvatarProactive | null }
  /**
   * 声で話す(ADR 0125)。マイクで聞いている・文字にしている間、アバター窓に小さなマイクの印と
   * 音量を出す。idle なら消す。level は 0〜1(0.1秒ごと)
   */
  | { kind: "mic"; state: "idle" | "listening" | "transcribing"; level: number }
  /**
   * 浮かぶパネル(ADR 0128 PR4)。調べもの・道具の結果・タイマーのうち、いま出す1枚。null なら消す。
   * どれを出すかはチャット窓の PanelBoard(features/panels/panelBoard.ts)が決める
   */
  | { kind: "panel"; panel: AvatarPanel | null };

import type { AvatarPanel } from "../panels/panelBoard";

/** アバター窓の吹き出しに出す声かけ。logId は「あとで」をどの声かけに付けるか(試しのときは null) */
export type AvatarProactive = { logId: string | null; say: string };

/** アバター窓 → チャット窓: 声かけへの答え(吹き出しのボタン) */
export type ProactiveReply = { logId: string | null; action: "reply" | "later" };

/** アバター窓の吹き出しに出す承認(コアの approval_required から、出すものだけ) */
export type AvatarApproval = {
  approvalId: string;
  say: string;
  risk: string;
  allowSession: boolean;
};

/** アバター窓 → チャット窓: 承認への答え */
export type ApprovalReply = {
  approvalId: string;
  decision: "approve" | "decline";
  scope: "once" | "session";
};

/**
 * アバター窓 → チャット窓: 体に触れられた(アバターに触れる機能。ADR 0120)。
 * アバター窓はコアへの接続権限を持たないので、チャット窓がコアの POST /v1/touch へ取り次ぐ。
 * 部位・押し方の名前は touchParts.ts・touchReactions.ts と同じ(コアの touch/lines.py とも同じ)
 */
export type TouchReport = {
  part: string;
  gesture: "tap" | "stroke" | "hold";
  strokes: number;
  heldMs: number;
  /** 居眠り中に触れて起こしたか */
  woke: boolean;
  /** 歯車の設定: セリフを読み上げるか / ときどき LLM の一言を使うか */
  voice: boolean;
  llm: boolean;
};

const CUE_EVENT = "avatar://cue";
const HELLO_EVENT = "avatar://hello";
const TOUCH_EVENT = "avatar://touch";
const APPROVAL_EVENT = "avatar://approval";
const PROACTIVE_EVENT = "avatar://proactive";
const VOICE_EVENT = "avatar://voice";
const CHANNEL = "sentinel-avatar-cue";
const isTauri = () => "__TAURI_INTERNALS__" in window;

type Wire =
  | { t: "cue"; cue: AvatarCue }
  | { t: "hello" }
  | { t: "touch"; touch: TouchReport }
  | { t: "approval"; reply: ApprovalReply }
  | { t: "proactive"; answer: ProactiveReply }
  | { t: "voice" };

let channel: BroadcastChannel | null = null;
const getChannel = () => (channel ??= new BroadcastChannel(CHANNEL));

function emitTo(target: string, event: string, payload?: unknown): void {
  void import("@tauri-apps/api/event")
    .then((m) => m.emitTo(target, event, payload))
    .catch(() => {}); // 相手の窓が無くても会話は止めない
}

function listenTauri<T>(event: string, cb: (payload: T) => void): () => void {
  let unlisten: (() => void) | undefined;
  let cancelled = false;
  void import("@tauri-apps/api/event").then(({ listen }) =>
    listen<T>(event, (e) => cb(e.payload)).then((u) => {
      if (cancelled) u();
      else unlisten = u;
    }),
  );
  return () => {
    cancelled = true;
    unlisten?.();
  };
}

function listenChannel(cb: (w: Wire) => void): () => void {
  const ch = new BroadcastChannel(CHANNEL);
  ch.onmessage = (e: MessageEvent<Wire>) => cb(e.data);
  return () => ch.close();
}

/** チャット窓 → アバター窓 */
export function sendCue(cue: AvatarCue): void {
  if (isTauri()) emitTo("avatar", CUE_EVENT, cue);
  else getChannel().postMessage({ t: "cue", cue } satisfies Wire);
}

export function onCue(cb: (cue: AvatarCue) => void): () => void {
  if (isTauri()) return listenTauri<AvatarCue>(CUE_EVENT, cb);
  return listenChannel((w) => w.t === "cue" && cb(w.cue));
}

/** アバター窓 → チャット窓: 「今の状態を教えて」 */
export function sendHello(): void {
  if (isTauri()) emitTo("main", HELLO_EVENT);
  else getChannel().postMessage({ t: "hello" } satisfies Wire);
}

export function onHello(cb: () => void): () => void {
  if (isTauri()) return listenTauri<null>(HELLO_EVENT, () => cb());
  return listenChannel((w) => w.t === "hello" && cb());
}

/** アバター窓 → チャット窓: 触れられた */
export function sendTouch(touch: TouchReport): void {
  if (isTauri()) emitTo("main", TOUCH_EVENT, touch);
  else getChannel().postMessage({ t: "touch", touch } satisfies Wire);
}

export function onTouch(cb: (touch: TouchReport) => void): () => void {
  if (isTauri()) return listenTauri<TouchReport>(TOUCH_EVENT, cb);
  return listenChannel((w) => w.t === "touch" && cb(w.touch));
}

/** アバター窓 → チャット窓: 承認への答え(吹き出しのボタン) */
export function sendApprovalAnswer(reply: ApprovalReply): void {
  if (isTauri()) emitTo("main", APPROVAL_EVENT, reply);
  else getChannel().postMessage({ t: "approval", reply } satisfies Wire);
}

export function onApprovalAnswer(cb: (reply: ApprovalReply) => void): () => void {
  if (isTauri()) return listenTauri<ApprovalReply>(APPROVAL_EVENT, cb);
  return listenChannel((w) => w.t === "approval" && cb(w.reply));
}

/** アバター窓 → チャット窓: 声かけへの答え(吹き出しの「返事する」「あとで」) */
export function sendProactiveAnswer(answer: ProactiveReply): void {
  if (isTauri()) emitTo("main", PROACTIVE_EVENT, answer);
  else getChannel().postMessage({ t: "proactive", answer } satisfies Wire);
}

export function onProactiveAnswer(cb: (answer: ProactiveReply) => void): () => void {
  if (isTauri()) return listenTauri<ProactiveReply>(PROACTIVE_EVENT, cb);
  return listenChannel((w) => w.t === "proactive" && cb(w.answer));
}

/**
 * アバター窓 → チャット窓: 右クリックメニューの「声で話す」(ADR 0125)。
 * アバター窓はコアへの接続権限を持たないので、チャット窓が聞き始め・聞き終えを取り次ぐ
 */
export function sendVoiceToggle(): void {
  if (isTauri()) emitTo("main", VOICE_EVENT);
  else getChannel().postMessage({ t: "voice" } satisfies Wire);
}

export function onVoiceToggle(cb: () => void): () => void {
  if (isTauri()) return listenTauri<null>(VOICE_EVENT, () => cb());
  return listenChannel((w) => w.t === "voice" && cb());
}
