// 待機中の「生きている感じ」(ADR 0121 の PR2。学習ノート 37)。
// 重心移動と、ときどきの仕草(髪を耳にかける・エプロンを整える・手を組み直す・あくび・小さく伸び)を
// 時刻から決める。three.js は使わない。骨に当てるのは舞台(avatarStage.ts)と腕の係(armRig.ts)の仕事。
//
// ときどきの仕草は「手の目標を一時的に差し替える」だけで作る。差し替えた目標へは armRig が
// いつもの速さで寄っていくので、動きの途中を一コマずつ書かなくても、なめらかに手が動く。

import type { AvatarState } from "../cueChannel";
import { approach } from "../smooth";
import type { HandGoal } from "./armPoses";

/** 体幹へ足す回転(ラジアン)。x=前へ傾く(頭はうつむく)向きが + */
export type TorsoOffset = { spineX: number; headX: number; headZ: number };

/** 仕草の 1 歩: 開始から t 秒で、手の目標をこれに差し替える(null の手は待機ポーズへ戻す) */
export type Step = {
  t: number;
  left?: HandGoal | null;
  right?: HandGoal | null;
  /** 手が目標へ寄る速さ(armRig の HAND_RATE の代わり。省略時は armRig の既定) */
  rate?: number;
  /** この歩のあいだの体幹の傾き */
  torso?: Partial<TorsoOffset>;
};

/** ときどきの仕草 1 つ。最後の歩の t で終わる */
export type IdleAction = { name: IdleActionName; steps: Step[] };
export type IdleActionName = "hair" | "apron" | "refold" | "yawn" | "stretch";

// ── 仕草の表(座標は armPoses.ts と同じ: [x=キャラの左, u=上, f=前]、長さは肩幅が単位) ──

/** 髪を耳にかける: 右手を右耳の横へ上げ、少し首をかしげて、戻す */
const HAIR: IdleAction = {
  name: "hair",
  steps: [
    {
      t: 0,
      right: {
        base: "head",
        at: [-0.38, 0.0, 0.15],
        along: [0.2, 0.75, -0.4],
        palm: [1, 0, 0.2],
        pole: [-0.5, -1, 0.3],
        shape: "relaxed",
      },
      rate: 3.5,
      torso: { headZ: -0.06 },
    },
    {
      t: 1.0,
      right: {
        base: "head",
        at: [-0.4, -0.05, -0.02],
        along: [0.1, 0.4, -0.9],
        palm: [1, 0, 0],
        pole: [-0.5, -1, 0.3],
        shape: "relaxed",
      },
      rate: 3,
      torso: { headZ: -0.06 },
    },
    { t: 1.7, right: null, rate: 3, torso: {} },
    { t: 2.8 },
  ],
};

/** エプロン(スカートの前)を整える: うつむき気味に、両手で腿の前を外へ撫でつける */
const APRON: IdleAction = {
  name: "apron",
  steps: [
    {
      t: 0,
      right: apronHand(-1, 0.2, -0.3),
      left: apronHand(1, 0.2, -0.3),
      rate: 3,
      torso: { headX: 0.16, spineX: 0.04 },
    },
    {
      t: 0.9,
      right: apronHand(-1, 0.42, -0.42),
      left: apronHand(1, 0.42, -0.42),
      rate: 2.5,
      torso: { headX: 0.16, spineX: 0.04 },
    },
    { t: 1.7, right: null, left: null, rate: 3, torso: {} },
    { t: 2.8 },
  ],
};

function apronHand(side: 1 | -1, x: number, u: number): HandGoal {
  return {
    base: "hips",
    at: [side * x, u, 0.68],
    along: [side * 0.25, -1, 0.15],
    palm: [0, 0, -1],
    pole: [side, -0.3, -0.6],
    shape: "flat",
  };
}

/** 手を組み直す: 両手を少し離してから、また組む */
const REFOLD: IdleAction = {
  name: "refold",
  steps: [
    {
      t: 0,
      right: refoldHand(-1),
      left: refoldHand(1),
      rate: 4,
    },
    { t: 0.6, right: null, left: null, rate: 4 },
    { t: 1.4 },
  ],
};

function refoldHand(side: 1 | -1): HandGoal {
  return {
    base: "hips",
    at: [side * 0.38, 0.3, 0.55],
    along: [-side * 0.5, -0.8, 0.2],
    palm: [-side * 0.6, 0, -0.8],
    pole: [side, -0.3, -0.6],
    shape: "relaxed",
  };
}

/** あくびを手で隠す(うとうと): 右手の指先をそろえて口元へ、顔を少し上げる */
const YAWN: IdleAction = {
  name: "yawn",
  steps: [
    {
      t: 0,
      right: {
        base: "head",
        at: [0.02, -0.38, 0.42],
        along: [0.55, 0.75, 0.1],
        palm: [0, 0, -1],
        pole: [-1, -1, 0],
        shape: "flat",
      },
      rate: 3,
      torso: { headX: -0.1, spineX: -0.02 },
    },
    { t: 1.8, right: null, rate: 2.5, torso: {} },
    { t: 3.0 },
  ],
};

/** 小さく伸び(うとうと): 両手を頭の上で組んで上へ、背中を少し反らす */
const STRETCH: IdleAction = {
  name: "stretch",
  steps: [
    {
      t: 0,
      right: stretchHand(-1),
      left: stretchHand(1),
      rate: 2.5,
      torso: { spineX: -0.07, headX: -0.12 },
    },
    { t: 2.0, right: null, left: null, rate: 2.5, torso: {} },
    { t: 3.2 },
  ],
};

function stretchHand(side: 1 | -1): HandGoal {
  return {
    base: "head",
    at: [side * 0.12, 1.0, 0.05],
    along: [-side * 0.6, 0.8, 0],
    palm: [0, 0.2, 1],
    pole: [side, 0, -0.3],
    shape: "together",
  };
}

export const IDLE_ACTIONS: Record<IdleActionName, IdleAction> = {
  hair: HAIR,
  apron: APRON,
  refold: REFOLD,
  yawn: YAWN,
  stretch: STRETCH,
};

/**
 * 状態ごとに選ぶ仕草と、その重み(多いほど選ばれやすい)。表に無い状態ではときどきの仕草を出さない
 * (話し中・考え中・聞いている・居眠り・困りは、それぞれの姿勢を崩さない)
 */
const CHOICES: Partial<Record<AvatarState, [IdleActionName, number][]>> = {
  idle: [
    ["hair", 1],
    ["apron", 1],
    ["refold", 1],
  ],
  // 高揚: 整える仕草は控え、手を組み直す(そわそわ)を多く
  excited: [
    ["refold", 3],
    ["hair", 1],
  ],
  // うとうと: あくびと伸び
  drowsy: [
    ["yawn", 2],
    ["stretch", 1],
  ],
};

/** ときどきの仕草の間隔(秒)。その状態が続いてから、この範囲のどこかで 1 回 */
export const IDLE_ACTION_GAP = { min: 30, max: 90 } as const;

/** 重心移動: 片足に体重を乗せ替える間隔(秒)と、腰の傾き(ラジアン) */
export const WEIGHT_SHIFT = { min: 20, max: 40, hipsZ: 0.035 } as const;

/** 今のフレームで腕の係と舞台に渡すもの */
export type IdleLifeFrame = {
  /** 手の目標の差し替え(undefined の手はいつもの姿勢) */
  left?: HandGoal;
  right?: HandGoal;
  /** 手が寄る速さの差し替え */
  rate?: number;
  /** 体幹へ足す傾き(滑らかにしてある) */
  torso: TorsoOffset;
  /** 重心移動の腰の傾き(滑らかにしてある。+ でキャラの左足に体重が乗る) */
  hipsZ: number;
  /** いま再生中の仕草(テストと開発用)。会話の仕草(gestures.ts)なら その名前 */
  playing: string | null;
};

export class IdleLife {
  /** false なら、ときどきの仕草を出さない(歯車の「待機中のときどきの仕草」)。重心移動は続ける */
  enabled = true;
  private state: AvatarState | null = null;
  private nextActionAt = 0;
  /**
   * 再生中の仕草。kind = idle(待機中のときどきの仕草)/ gesture(会話の仕草。gestures.ts)。
   * 会話の仕草は状態が変わっても(話し終えて待機に戻っても)最後まで続ける
   */
  private action: {
    def: { name: string; steps: Step[] };
    startedAt: number;
    kind: "idle" | "gesture";
  } | null = null;
  private last: IdleActionName | null = null;
  private nextShiftAt = 0;
  private shiftSide = 1;
  private readonly frame: IdleLifeFrame = {
    torso: { spineX: 0, headX: 0, headZ: 0 },
    hipsZ: 0,
    playing: null,
  };

  /** random はテストで決まった並びに差し替えられるようにしている */
  constructor(private readonly random: () => number = Math.random) {}

  /**
   * 時刻 t の差し替えを返す。busy = 触れ合いの動き・撫でられている最中(ときどきの仕草を始めない)
   */
  update(state: AvatarState, t: number, dt: number, busy = false): IdleLifeFrame {
    if (state !== this.state) {
      // 状態が変わったら、再生中の仕草はやめて、次の仕草まで間隔を取り直す
      this.state = state;
      if (this.action?.kind === "idle") this.action = null;
      this.nextActionAt = t + this.gap();
    }
    if (busy && this.action?.kind === "idle") this.action = null;

    // ときどきの仕草を始める
    const choices = CHOICES[state];
    if (!this.action && this.enabled && !busy && choices && t >= this.nextActionAt) {
      const name = this.pick(choices);
      this.action = { def: IDLE_ACTIONS[name], startedAt: t, kind: "idle" };
      this.last = name;
      this.nextActionAt = t + this.gap();
    }

    // 再生中の仕草の、いまの歩
    const f = this.frame;
    f.left = undefined;
    f.right = undefined;
    f.rate = undefined;
    let torso: Partial<TorsoOffset> = {};
    if (this.action) {
      const { def, startedAt } = this.action;
      const e = t - startedAt;
      const end = def.steps[def.steps.length - 1].t;
      if (e >= end) {
        this.action = null;
      } else {
        // 腕ごとに「最後に指定された目標」を使う(null なら待機ポーズへ戻す)
        let left: HandGoal | null | undefined;
        let right: HandGoal | null | undefined;
        for (const s of def.steps) {
          if (s.t > e) break;
          if (s.left !== undefined) left = s.left;
          if (s.right !== undefined) right = s.right;
          if (s.rate !== undefined) f.rate = s.rate;
          if (s.torso !== undefined) torso = s.torso;
        }
        f.left = left ?? undefined;
        f.right = right ?? undefined;
      }
    }
    f.playing = this.action ? this.action.def.name : null;
    f.torso.spineX = approach(f.torso.spineX, torso.spineX ?? 0, 3, dt);
    f.torso.headX = approach(f.torso.headX, torso.headX ?? 0, 3, dt);
    f.torso.headZ = approach(f.torso.headZ, torso.headZ ?? 0, 3, dt);

    // 重心移動: 20〜40 秒ごとに、体重を乗せる足を替える(居眠り中は動かさない)
    if (t >= this.nextShiftAt) {
      this.shiftSide = -this.shiftSide;
      this.nextShiftAt =
        t + WEIGHT_SHIFT.min + this.random() * (WEIGHT_SHIFT.max - WEIGHT_SHIFT.min);
    }
    const shift = state === "sleeping" ? 0 : this.shiftSide * WEIGHT_SHIFT.hipsZ;
    // 2 秒ほどかけて移る
    f.hipsZ = approach(f.hipsZ, shift, 1.2, dt);
    return f;
  }

  /** 次の仕草までの間隔(秒) */
  private gap(): number {
    return IDLE_ACTION_GAP.min + this.random() * (IDLE_ACTION_GAP.max - IDLE_ACTION_GAP.min);
  }

  /** 重みに従って選ぶ。直前と同じ仕草は(ほかに候補があれば)選ばない */
  private pick(choices: [IdleActionName, number][]): IdleActionName {
    const pool = choices.length > 1 ? choices.filter(([n]) => n !== this.last) : choices;
    const total = pool.reduce((s, [, w]) => s + w, 0);
    let r = this.random() * total;
    for (const [name, w] of pool) {
      r -= w;
      if (r < 0) return name;
    }
    return pool[pool.length - 1][0];
  }

  /** 仕草をすぐに始める(開発用の試験パネル・PR3 の「仕草を試す」の下地) */
  play(name: IdleActionName, t: number): void {
    this.action = { def: IDLE_ACTIONS[name], startedAt: t, kind: "idle" };
    this.last = name;
  }

  /**
   * 会話の仕草(gestures.ts)を始める。再生中の仕草は止めて差し替える。
   * 次のときどきの仕草までの間隔も取り直す(会話の直後に続けて動かないように)
   */
  /** 次のときどきの仕草を、少なくとも IDLE_ACTION_GAP.min 秒あとへ回す(ファイルの仕草を再生したとき) */
  deferIdle(t: number): void {
    this.nextActionAt = Math.max(this.nextActionAt, t + IDLE_ACTION_GAP.min);
  }

  playGesture(def: { name: string; steps: Step[] }, t: number): void {
    this.action = { def, startedAt: t, kind: "gesture" };
    this.nextActionAt = Math.max(this.nextActionAt, t + IDLE_ACTION_GAP.min);
  }
}
