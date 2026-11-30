// 口パク(アバターの舞台 avatarStage.ts の部品。設計の健康診断 2026-11-30 の M3)。
// 口の動きの元は2つ: 文字から作った「時刻つきの口の並び」(lipsync.ts)と、声の音量。
// 時刻を受け取って、母音ごとの口の開き(0〜1)を返す。

import {
  buildTimeline,
  sampleTimeline,
  textToVisemes,
  timelineDuration,
  type Segment,
  type Vowel,
} from "./lipsync";

/**
 * 声の波形の大きさ(RMS)から口の開きを決める。0.02〜0.2 を 0〜1 に。
 * 母音は分からないので「あ」で代用する
 */
export function openFromWave(buf: Float32Array): number {
  let sum = 0;
  for (const x of buf) sum += x * x;
  const rms = Math.sqrt(sum / buf.length);
  return Math.min(1, Math.max(0, (rms - 0.02) / 0.18));
}

export class Mouth {
  private timeline: Segment[] = [];
  private startedAt = -1;
  private analyser: AnalyserNode | null = null;
  private buf: Float32Array<ArrayBuffer> | null = null;

  /** 文字列から口パクを時刻 t に始める。戻り値は再生にかかる秒数 */
  speak(text: string, t: number, moraSec?: number): number {
    this.detachAudio();
    this.timeline = buildTimeline(textToVisemes(text), moraSec);
    this.startedAt = t;
    return timelineDuration(this.timeline);
  }

  /** 時刻つきの口の並びを時刻 t に始める(TTS が作ったタイムライン) */
  play(timeline: Segment[], t: number): void {
    this.detachAudio();
    this.timeline = timeline;
    this.startedAt = t;
  }

  /** 口パクを止めて口を閉じる */
  stop(): void {
    this.timeline = [];
  }

  /** 音声要素の音量で口を動かす(声の中身は見ずに「大きさ → 口の開き」だけ) */
  attachAudio(analyser: AnalyserNode | null): void {
    this.timeline = [];
    this.analyser = analyser;
    this.buf = analyser ? new Float32Array(analyser.fftSize) : null;
  }

  private detachAudio(): void {
    this.analyser = null;
    this.buf = null;
  }

  /** 時刻 t の母音ごとの口の開き。並びを最後まで再生したら、並びを捨てる */
  weights(t: number): Record<Vowel, number> {
    if (this.analyser && this.buf) {
      this.analyser.getFloatTimeDomainData(this.buf);
      return { aa: openFromWave(this.buf), ih: 0, ou: 0, ee: 0, oh: 0 };
    }
    if (this.timeline.length > 0) {
      const local = t - this.startedAt;
      if (local > timelineDuration(this.timeline)) this.timeline = [];
      return sampleTimeline(this.timeline, local);
    }
    return { aa: 0, ih: 0, ou: 0, ee: 0, oh: 0 };
  }
}
