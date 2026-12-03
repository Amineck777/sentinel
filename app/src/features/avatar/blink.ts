// ランダムなまばたき(アバターの舞台 avatarStage.ts の部品。設計の健康診断 2026-11-30 の M3)。
// 時刻を受け取って、まぶたの閉じ具合(0=開いている〜1=閉じている)を返すだけ。three.js は使わない。

export class Blinker {
  /** false ならいつも開いたまま(設定の「まばたき」) */
  enabled = true;
  private nextAt = 2;
  private startedAt = -1;
  private double = false;

  /** random はテストで決まった並びに差し替えられるようにしている */
  constructor(private readonly random: () => number = Math.random) {}

  /**
   * 今すぐまばたきする(視線や首が大きく動いたとき。人は目を大きく動かすときにまばたきしやすい)。
   * まばたきの最中や、次のまばたきが 0.5 秒以内に来るなら何もしない(続けて閉じすぎないように)
   */
  trigger(t: number): void {
    if (!this.enabled || this.startedAt >= 0 || this.nextAt - t < 0.5) return;
    this.startedAt = t;
  }

  /** 時刻 t(秒)のまぶたの閉じ具合。呼ぶと次のまばたきの予定も進む */
  weight(t: number): number {
    if (!this.enabled) return 0;
    if (this.startedAt < 0 && t >= this.nextAt) {
      this.startedAt = t;
    }
    if (this.startedAt < 0) return 0;
    const p = (t - this.startedAt) / 0.15; // 0.15 秒で閉じて開く
    if (p >= 1) {
      this.startedAt = -1;
      // 3〜6 秒おき。ときどき 2 回続けてまばたきする(一定間隔だと機械っぽく見える)
      this.double = !this.double && this.random() < 0.2;
      this.nextAt = t + (this.double ? 0.12 : 3 + this.random() * 3);
      return 0;
    }
    return Math.sin(Math.PI * p);
  }
}
