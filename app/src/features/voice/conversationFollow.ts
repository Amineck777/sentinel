/**
 * 会話モード(ADR 0125 PR5)。声で話しかけたターンの返事をエヴァが言い終えたら、
 * 続けてもう一度聞き始める。キーを押し直さずに、やりとりを続けられる。
 *
 * 「言い終えた」は画面にしか分からない(声を鳴らしているのは画面)。そこで:
 *   - 声が出る見込みがある: 返事の文字が出そろい(message_done)、コアが読み上げを作り終え
 *     (audio_done)、さらに画面の再生が止まったとき
 *   - 声が出ない: 返事の文字が出そろったとき
 * どちらも、そのあと AFTER_MS 待ってから聞き始める(最後の音の余韻をマイクが拾わないように)。
 * 入力欄から打ったターン・声かけ・挨拶のあとでは聞かない。話さなければコアが8秒で取りやめる。
 */
export const AFTER_MS = 600;

export type FollowDeps = {
  /** 画面がいま声を鳴らしているか */
  playing: () => boolean;
  setTimer: (fn: () => void, ms: number) => number;
  clearTimer: (id: number) => void;
};

/** 画面の様子で変わる値(描画のあとに configure で渡し直す) */
export type FollowConfig = {
  /** 会話モードがオンか(歯車)。聞き始める直前に見る */
  enabled: boolean;
  /** 声で返事が届く見込みがあるか(声がオンで、エンジンにも繋がっている) */
  voiceExpected: boolean;
  /** 聞き始める(コアの /stt/listen に follow: true で) */
  listen: () => void;
};

export class ConversationFollower {
  private armed = false; // 声で話しかけたターンの返事を待っている
  private textDone = false;
  private audioDone = false;
  private timer: number | null = null;
  private cfg: FollowConfig = { enabled: false, voiceExpected: false, listen: () => {} };

  constructor(private deps: FollowDeps) {}

  configure(cfg: FollowConfig): void {
    this.cfg = cfg;
  }

  /** 声で話しかけた文がチャットへ送られた */
  voiceSent(): void {
    this.cancel();
    this.armed = true;
    this.textDone = false;
    this.audioDone = false;
  }

  /** 入力欄から打って送った・聞き始めた・キャラを切り替えた: 続けて聞くのはやめる */
  cancel(): void {
    this.armed = false;
    if (this.timer !== null) this.deps.clearTimer(this.timer);
    this.timer = null;
  }

  messageDone(): void {
    if (!this.armed) return;
    this.textDone = true;
    this.check();
  }

  audioFinished(): void {
    if (!this.armed) return;
    this.audioDone = true;
    this.check();
  }

  /** 画面の再生が始まった / 止まった */
  audio(playing: boolean): void {
    if (playing && this.timer !== null) {
      // 待っている間に次の文が鳴り始めた。止まるまで待ち直す
      this.deps.clearTimer(this.timer);
      this.timer = null;
    }
    if (!playing) this.check();
  }

  private check(): void {
    if (!this.armed || !this.textDone || this.timer !== null) return;
    if (this.cfg.voiceExpected && (!this.audioDone || this.deps.playing())) return;
    this.timer = this.deps.setTimer(() => {
      this.timer = null;
      if (!this.armed || this.deps.playing()) return;
      this.armed = false;
      if (this.cfg.enabled) this.cfg.listen();
    }, AFTER_MS);
  }
}
