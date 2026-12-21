/**
 * アバターの「演出係」。チャット窓の中で会話の出来事を受け取り、アバターの状態を決めて
 * アバター窓へ送る(cueChannel)。状態の決め方は優先度の高い順に:
 *
 *   error(コアや LLM に繋がらない) > listening(マイクで聞いている。ADR 0125)
 *   > speaking(声を鳴らしている・声なしで返事を見せている)
 *   > thinking(送ってから最初の返事が来るまで・声を文字にしている) > listening(マスターが入力中) > idle
 *
 * 居眠り(sleeping)は「操作が無い時間」をアバター窓が数えて自分で決める。
 * 疑似感情の気分(うとうと・高揚・待機中の顔)は、コアの mood イベントをそのまま渡す(ADR 0118)。
 * 声がオンのときの吹き出し・口パク・表情は、声と同じタイミングで lipsyncChannel から届くので、
 * ここでは「声が出ないとき」の吹き出しと表情だけを送る。
 */
import {
  onHello,
  sendCue,
  type AvatarApproval,
  type AvatarProactive,
  type AvatarCue,
  type CoreEmotion,
  type CueState,
  type MoodState,
} from "./cueChannel";
import { stripCitations, type Source } from "../search/sources";
import { PanelBoard, type AvatarPanel } from "../panels/panelBoard";
import { MIC_IDLE, nextMic, type MicView, type SttEvent } from "../voice/voiceInput";

type BaseState = CueState;

/** 声かけの吹き出し(ボタンつき)を出しておく長さ */
export const PROACTIVE_BUBBLE_MS = 120_000;

export class AvatarDirector {
  private connectionError: string | null = null;
  private typing = false;
  private waiting = false; // 送信・挨拶から最初の返事まで
  private streaming = false; // 声なしで返事を流している
  private audioPlaying = false;
  private audioThisTurn = false;
  private voiceExpected = false;
  private replyText = "";
  private lastState: BaseState | null = null;
  private lastDetail: string | undefined;
  private bubbleTimer: number | undefined;
  private lastMood: AvatarCue | null = null;
  // 待っている承認(ADR 0123)。アバター窓が開き直したら送り直す
  private approvalView: AvatarApproval | null = null;
  // エヴァからの声かけ(ADR 0124)。ボタンつきの吹き出しを、答えるかしばらくたつまで出す
  private proactiveView: AvatarProactive | null = null;
  private proactiveTimer: number | undefined;
  // マイクの様子(声で話す。ADR 0125)
  private micView: MicView = MIC_IDLE;
  private readonly unlisten: () => void;
  // 状態が変わったら知らせる相手(チャット窓左上の声のアイコン。ADR 0128)
  private readonly stateListeners = new Set<(state: BaseState) => void>();
  // 浮かぶパネル(ADR 0128 PR4)。どれを出すかは PanelBoard が決め、変わったときだけ送る
  private readonly panels = new PanelBoard();
  private panelSent: AvatarPanel | null = null;
  private panelTimer: number | undefined;

  constructor() {
    // アバター窓が開き直したら、今の状態を送り直す
    this.unlisten = onHello(() => {
      this.lastState = null;
      this.update();
      if (this.lastMood) sendCue(this.lastMood);
      if (this.approvalView) sendCue({ kind: "approval", approval: this.approvalView });
      if (this.proactiveView) sendCue({ kind: "proactive", proactive: this.proactiveView });
      if (this.micView.state !== "idle") this.sendMic();
      if (this.panelSent) sendCue({ kind: "panel", panel: this.panelSent });
    });
  }

  /** 状態(idle・listening・thinking・speaking・error…)が変わるたびに呼ばれる。今の状態もすぐ渡す。戻り値で解除 */
  onState(cb: (state: BaseState) => void): () => void {
    this.stateListeners.add(cb);
    cb(this.current().state);
    return () => {
      this.stateListeners.delete(cb);
    };
  }

  dispose(): void {
    this.unlisten();
    window.clearTimeout(this.bubbleTimer);
    window.clearTimeout(this.panelTimer);
    window.clearTimeout(this.proactiveTimer);
  }

  // --- 浮かぶパネル(ADR 0128 PR4) ---

  /** 調べものを始めた(tool_started) */
  panelSearchStarted(id: string, query: string | null, url: string | null): void {
    this.panels.searchStarted(id, query, url, Date.now());
    this.syncPanel();
  }

  /** 調べものが終わった(tool_finished) */
  panelSearchFinished(id: string, ok: boolean): void {
    this.panels.searchFinished(id, ok, Date.now());
    this.syncPanel();
  }

  /** 返事の出典(sources) */
  panelSources(id: string, sources: Source[]): void {
    const list = sources.map((s) => ({ n: s.n, title: s.title, domain: s.domain, url: s.url }));
    this.panels.sources(id, list, Date.now());
    this.syncPanel();
  }

  /** 道具を使った(tool_result) */
  panelToolResult(
    what: string,
    ok: boolean,
    timer: { id: string; label: string; seconds: number } | null,
  ): void {
    this.panels.toolResult(what, ok, timer, Date.now());
    this.syncPanel();
  }

  /** タイマーが鳴った(timer_done) */
  panelTimerDone(id: string): void {
    this.panels.timerDone(id);
    this.syncPanel();
  }

  /** いま出すパネルが変わっていればアバター窓へ送り、次に変わりうる時刻に見直しを予約する */
  private syncPanel(): void {
    const now = Date.now();
    const panel = this.panels.current(now);
    if (panel !== this.panelSent) {
      this.panelSent = panel;
      sendCue({ kind: "panel", panel });
    }
    window.clearTimeout(this.panelTimer);
    const next = this.panels.nextChangeAt();
    if (next != null) {
      this.panelTimer = window.setTimeout(() => this.syncPanel(), Math.max(50, next - now));
    }
  }

  /**
   * エヴァからの声かけを、「返事する」「あとで」つきの吹き出しに出す / 消す(ADR 0124)。
   * 答えなくても PROACTIVE_BUBBLE_MS たてば消える(コアは5分返事が無ければ「無視」と数える)
   */
  proactive(view: AvatarProactive | null): void {
    window.clearTimeout(this.proactiveTimer);
    this.proactiveView = view;
    sendCue({ kind: "proactive", proactive: view });
    if (view) {
      this.proactiveTimer = window.setTimeout(() => this.proactive(null), PROACTIVE_BUBBLE_MS);
    }
  }

  /**
   * 承認のお願いを吹き出しに出す / 消す(ADR 0123)。声がオンならセリフはコアが読み上げる。
   * 承認を待つ間はターンが止まっているので、「考え中」の「…」は解いておく
   */
  approval(view: AvatarApproval | null): void {
    this.approvalView = view;
    if (view) this.cancelWaiting();
    sendCue({ kind: "approval", approval: view });
  }

  /**
   * 声で話す(ADR 0125)の知らせ。聞いている間は「聞いている」姿勢とマイクの印、
   * 文字にしている間は「考え中」にする。マイクテストの知らせはここへ来ない(useChat が除く)
   */
  mic(e: SttEvent): void {
    const before = this.micView;
    this.micView = nextMic(before, e);
    if (this.micView === before) return;
    if (this.micView.state === "listening" && this.proactiveView) this.proactive(null);
    this.sendMic();
    this.update();
  }

  private sendMic(): void {
    sendCue({ kind: "mic", state: this.micView.state, level: this.micView.level });
  }

  /** null なら正常。文字列はアバターの吹き出しに出す説明 */
  setConnectionError(message: string | null): void {
    this.connectionError = message;
    this.update();
  }

  /** 声がオンで、エンジンにも繋がっているか(声で返事が届く見込みがあるか) */
  setVoiceExpected(on: boolean): void {
    this.voiceExpected = on;
  }

  setTyping(on: boolean): void {
    if (this.typing === on) return;
    this.typing = on;
    this.update();
  }

  /** マスターが送信した(挨拶の開始も同じ扱い。nod は送信のときだけ) */
  startTurn(withNod: boolean): void {
    if (this.proactiveView) this.proactive(null); // 話しかけた = 声かけへの返事。ボタンはもう要らない
    if (withNod) sendCue({ kind: "nod" });
    this.waiting = true;
    this.streaming = false;
    this.audioThisTurn = false;
    this.replyText = "";
    this.update();
  }

  token(delta: string): void {
    this.replyText += delta;
    if (this.voiceExpected || this.audioThisTurn) return; // 声が来るのを待つ(thinking のまま)
    this.waiting = false;
    this.streaming = true;
    this.bubble(false);
    this.update();
  }

  /** コアから気分が届いた。アバター窓へそのまま渡す(開き直したときのために覚えておく) */
  mood(avatar: MoodState | null, face: CoreEmotion, strength: number): void {
    this.lastMood = { kind: "mood", avatar, face, strength };
    sendCue(this.lastMood);
  }

  /**
   * ネット検索を始めた(ADR 0119)。決まった一言を吹き出しに出し、考え中のまま待つ。
   * 声がオンのときは、コアがその一言を読み上げ、吹き出しは声と一緒に lipsync 側から届く
   */
  searching(line: string): void {
    if (this.voiceExpected || this.audioThisTurn) return;
    if (line) sendCue({ kind: "bubble", text: line, final: false });
  }

  emotion(emotion: CoreEmotion): void {
    // 声があるときは、その文を話し始めたときに表情を変える(lipsync 側)
    if (!this.voiceExpected && !this.audioThisTurn) sendCue({ kind: "emotion", emotion });
  }

  /**
   * 文ごとの仕草(ADR 0121)。声があるときは、その文を話し始めたときに lipsync 側から動くので、
   * ここでは声が無いときだけ送る。出すかどうか(量・間隔)はアバター窓の門番が決める
   */
  gesture(gesture: string, source: "tag" | "guess"): void {
    if (!this.voiceExpected && !this.audioThisTurn) sendCue({ kind: "gesture", gesture, source });
  }

  messageDone(): void {
    this.waiting = false;
    if (!this.audioThisTurn && this.replyText) {
      // 声が出なかった(声オフ・エンジン不調)ので、文字の吹き出しで見せる
      this.bubble(true);
      this.streaming = true;
      // 吹き出しを読む間だけ「話し中」の姿勢にして、その後は待機へ
      window.clearTimeout(this.bubbleTimer);
      this.bubbleTimer = window.setTimeout(
        () => {
          this.streaming = false;
          this.update();
        },
        Math.min(8000, 1500 + this.replyText.length * 60),
      );
    } else {
      this.streaming = false;
    }
    this.update();
  }

  /** 話している・返事を待っている・書いている最中か(触れ合いのセリフで遮らないため) */
  get busy(): boolean {
    return this.waiting || this.streaming || this.audioPlaying;
  }

  /**
   * 触れ合いの返事(アバターに触れる機能)。声で読み上げたときは、吹き出しは声と一緒に
   * lipsync 側から届くので、ここでは声が無いときだけ吹き出しを出す。face はコアが重ねる表情
   */
  touchReply(line: string | null, face: CoreEmotion | null, spoke: boolean): void {
    if (face) sendCue({ kind: "emotion", emotion: face });
    if (line && !spoke) sendCue({ kind: "bubble", text: line, final: true });
  }

  /** 返事の音声が届いた(鳴り始めは audioActivity で知る) */
  audioArrived(): void {
    this.audioThisTurn = true;
  }

  /** 声が鳴り始めた / 鳴り終わった(VoicePlayer から) */
  audioActivity(playing: boolean): void {
    this.audioPlaying = playing;
    if (playing) this.waiting = false;
    this.update();
  }

  /** 生成が失敗したときなど、待ちを解く */
  cancelWaiting(): void {
    this.waiting = false;
    this.update();
  }

  private bubble(final: boolean): void {
    // 出典の番号([1] など)は吹き出しには出さない(出典はチャット窓に並べる)
    const text = stripCitations(this.replyText).trim();
    if (text) sendCue({ kind: "bubble", text, final });
  }

  private current(): { state: BaseState; detail?: string } {
    if (this.connectionError) return { state: "error", detail: this.connectionError };
    if (this.micView.state === "listening") return { state: "listening" };
    if (this.audioPlaying || this.streaming) return { state: "speaking" };
    if (this.waiting || this.micView.state === "transcribing") return { state: "thinking" };
    if (this.typing) return { state: "listening" };
    return { state: "idle" };
  }

  private update(): void {
    const { state, detail } = this.current();
    if (state === this.lastState && detail === this.lastDetail) return;
    this.lastState = state;
    this.lastDetail = detail;
    const cue: AvatarCue = { kind: "state", state, ...(detail ? { detail } : {}) };
    sendCue(cue);
    for (const cb of this.stateListeners) cb(state);
  }
}
