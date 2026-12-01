/**
 * 押し方の見分け(アバターに触れる機能。設計 v0.1「押し方の見分け方」)。
 *
 * 左ボタンを押してから離すまでのマウスの動きを見て、
 *   - タッチ(つつく): すぐ離し、ほとんど動かさない
 *   - 撫で: 頭・髪の上で、小さく往復する
 *   - 長押し: ほとんど動かさず長く押す(頭なら撫でと同じに扱うのは使う側が決める)
 *   - 窓の移動: 大きく動かした
 * のどれかに決める。
 *
 * 以前は押した瞬間に窓のドラッグを始めていたので、OS がマウスを持っていってしまい、
 * 動きを見ることができなかった。いまは「しきい値を超えた時点」で初めて drag を返し、
 * そこで AvatarApp が窓のドラッグを始める(ボタンを押したままなら途中からでも OS の移動が始まる)。
 *
 * three.js も DOM も知らない純粋な計算にしてある(時刻と座標を渡すだけでテストできる)。
 */

/**
 * 見分けのしきい値。使いながら詰める値(MAINTENANCE.md「アバターに触れる」に意味を書いてある)。
 * px は窓の CSS ピクセル、ms はミリ秒
 */
export const GESTURE = {
  /** これより長く押したまま動かさなければ長押し */
  HOLD_MS: 1000,
  /** 頭以外で押したとき、これ以上動いたら窓の移動 */
  MOVE_PX: 6,
  /** 頭・髪で押したとき、押した点からこれ以上離れたら(撫でではなく)窓の移動 */
  STROKE_SPAN_PX: 80,
  /** 撫でている最中は手がずれやすいので、移動とみなす距離をこの倍だけ広げる */
  STROKE_DRIFT_FACTOR: 2,
  /** 向きが変わったとみなす戻りの大きさ(手ぶれを往復と数えないため) */
  STROKE_TURN_PX: 8,
  /** この回数だけ向きが変われば撫で(1 往復 = 2 回) */
  STROKE_MIN_TURNS: 2,
  /** タッチを確定するまで待つ時間。この間にもう1回押されたらダブルクリック(調整パネル)にする */
  DOUBLE_MS: 300,
} as const;

/** 押している途中の知らせ */
export type GestureStep =
  | { kind: "none" }
  /** 窓の移動を始める(このあと mouseup は届かないことがあるので、見分けはここで終わり) */
  | { kind: "drag" }
  /** 撫での往復が1つ進んだ。strokes はこれまでに向きが変わった回数 */
  | { kind: "stroke"; strokes: number };

/** 離したときの結果 */
export type GestureEnd =
  | { kind: "none" }
  | { kind: "tap" }
  | { kind: "hold"; heldMs: number }
  | { kind: "stroke-end"; strokes: number; heldMs: number };

/** 1つの軸(横か縦)の往復を数える */
class TurnCounter {
  private dir = 0; // -1 / 0(まだ向きが決まっていない)/ 1
  private extreme: number;
  turns = 0;

  constructor(start: number) {
    this.extreme = start;
  }

  /** 位置 v を足す。向きが変わったら true */
  push(v: number): boolean {
    const d = v - this.extreme;
    if (this.dir === 0) {
      // 最初の向きは、手ぶれより大きく動いたときに決める
      if (Math.abs(d) >= GESTURE.STROKE_TURN_PX) {
        this.dir = Math.sign(d);
        this.extreme = v;
      }
      return false;
    }
    if (d * this.dir > 0) {
      // 同じ向きにさらに進んだ: 折り返し点を更新するだけ
      this.extreme = v;
      return false;
    }
    if (-d * this.dir >= GESTURE.STROKE_TURN_PX) {
      // 折り返し点から十分に戻った: 向きが変わった
      this.dir = -this.dir;
      this.extreme = v;
      this.turns += 1;
      return true;
    }
    return false;
  }
}

export class GestureTracker {
  private down: {
    x: number;
    y: number;
    t: number;
    /** 頭・髪で押したか(撫でを受け付けるか) */
    strokeable: boolean;
  } | null = null;
  private moved = 0;
  private dragging = false;
  private stroking = false;
  private turnsX: TurnCounter | null = null;
  private turnsY: TurnCounter | null = null;

  /** 押している最中か(クリック透過を止めておくのに使う) */
  get active(): boolean {
    return this.down !== null && !this.dragging;
  }

  /** 撫でている最中か */
  get isStroking(): boolean {
    return this.stroking;
  }

  /** ボタンを押した。strokeable は押した場所が頭・髪なら true */
  start(x: number, y: number, t: number, strokeable: boolean): void {
    this.down = { x, y, t, strokeable };
    this.moved = 0;
    this.dragging = false;
    this.stroking = false;
    this.turnsX = new TurnCounter(x);
    this.turnsY = new TurnCounter(y);
  }

  /** 押したまま動いた */
  move(x: number, y: number): GestureStep {
    const d = this.down;
    if (!d || this.dragging) return { kind: "none" };
    const dist = Math.hypot(x - d.x, y - d.y);
    this.moved = Math.max(this.moved, dist);

    // 頭以外: 少しでも動いたら窓の移動(これまでと同じ操作感)
    if (!d.strokeable) {
      if (dist >= GESTURE.MOVE_PX) return this.toDrag();
      return { kind: "none" };
    }

    // 頭・髪: 押した点から大きく離れたら窓の移動。撫でている最中は手のずれを広めに許す
    const span = GESTURE.STROKE_SPAN_PX * (this.stroking ? GESTURE.STROKE_DRIFT_FACTOR : 1);
    if (dist >= span) return this.toDrag();

    // 横か縦の往復を数える(撫でる向きは人それぞれなので、多いほうを使う)
    const turnedX = this.turnsX!.push(x);
    const turnedY = this.turnsY!.push(y);
    if (!turnedX && !turnedY) return { kind: "none" };
    const strokes = Math.max(this.turnsX!.turns, this.turnsY!.turns);
    if (strokes < GESTURE.STROKE_MIN_TURNS) return { kind: "none" };
    this.stroking = true;
    return { kind: "stroke", strokes };
  }

  /** ボタンを離した */
  end(t: number): GestureEnd {
    const d = this.down;
    this.down = null;
    if (!d || this.dragging) return { kind: "none" };
    const heldMs = t - d.t;
    if (this.stroking) {
      const strokes = Math.max(this.turnsX?.turns ?? 0, this.turnsY?.turns ?? 0);
      return { kind: "stroke-end", strokes, heldMs };
    }
    // 動かしたが撫でにも移動にもならなかった(頭の上で少しもぞもぞした)ものは何もしない
    if (this.moved >= GESTURE.MOVE_PX) return { kind: "none" };
    if (heldMs >= GESTURE.HOLD_MS) return { kind: "hold", heldMs };
    return { kind: "tap" };
  }

  /** 途中でやめる(窓がフォーカスを失った・右クリックされた など) */
  cancel(): void {
    this.down = null;
    this.dragging = false;
    this.stroking = false;
  }

  private toDrag(): GestureStep {
    this.dragging = true;
    this.stroking = false;
    return { kind: "drag" };
  }
}
