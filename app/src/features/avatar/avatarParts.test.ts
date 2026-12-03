// アバターの動きの部品(blink・mouth・gaze・pose・face・outfit)のテスト。設計の健康診断 2026-11-30 の M3。
// 部品は時刻を受け取って値を返すだけなので、three.js の描画なしで確かめられる。
// 乱数は「決まった値を順に返す関数」に差し替える。
import { describe, expect, it } from "vitest";
import * as THREE from "three";
import { Blinker } from "./blink";
import { expressionSpeed, faceTargets, yawnOf } from "./face";
import { Gaze } from "./gaze";
import { Mouth, openFromWave } from "./mouth";
import { applyHiddenParts, collectParts, partNameOf } from "./outfit";
import { POSE, Posture } from "./pose";
import { approach } from "./smooth";

/** 決まった値を順に返す偽の乱数。最後まで使ったら最後の値を返し続ける */
const seq = (...values: number[]) => {
  let i = 0;
  return () => values[Math.min(i++, values.length - 1)];
};
const closed = { aa: 0, ih: 0, ou: 0, ee: 0, oh: 0 };

describe("approach(滑らかに近づける)", () => {
  it("dt が大きいほど目標に近づき、行き過ぎない", () => {
    const a = approach(0, 1, 3, 0.016);
    const b = approach(0, 1, 3, 0.1);
    expect(a).toBeGreaterThan(0);
    expect(b).toBeGreaterThan(a);
    expect(approach(0, 1, 3, 100)).toBeCloseTo(1, 10);
  });

  it("2回に分けても1回で進めても同じ所に着く(フレームレートに依らない)", () => {
    const twice = approach(approach(0, 1, 5, 0.05), 1, 5, 0.05);
    expect(twice).toBeCloseTo(approach(0, 1, 5, 0.1), 12);
  });
});

describe("Blinker(まばたき)", () => {
  it("2 秒までは開いていて、そこから 0.15 秒で閉じて開く", () => {
    const b = new Blinker(seq(0.9, 0));
    expect(b.weight(1.9)).toBe(0);
    expect(b.weight(2.0)).toBe(0); // 始まった瞬間はまだ開いている
    expect(b.weight(2.075)).toBeCloseTo(1, 6); // 半分の時間で閉じきる
    expect(b.weight(2.16)).toBe(0); // 終わり。次は 3 + 0*3 = 3 秒後の 5.16 秒
    expect(b.weight(5.1)).toBe(0);
    expect(b.weight(5.17)).toBe(0); // 予定を過ぎた最初のフレームで始まる(その瞬間は開いている)
    expect(b.weight(5.2)).toBeGreaterThan(0);
  });

  it("ときどき 2 回続けてまばたきする(0.12 秒後にもう1回)", () => {
    const b = new Blinker(seq(0.1)); // 0.1 < 0.2 なので2回目あり
    b.weight(2.0);
    b.weight(2.2); // 1回目が終わる。次は 0.12 秒後の 2.32 秒
    expect(b.weight(2.31)).toBe(0);
    expect(b.weight(2.33)).toBe(0); // 2回目の始まり
    expect(b.weight(2.36)).toBeGreaterThan(0);
  });

  it("enabled=false ならいつも開いている", () => {
    const b = new Blinker(seq(0.9));
    b.enabled = false;
    for (const t of [0, 2, 2.07, 3, 10]) expect(b.weight(t)).toBe(0);
  });
});

describe("Mouth(口パク)", () => {
  it("声の大きさ(RMS)0.02 以下は閉じ、0.2 以上は全開", () => {
    expect(openFromWave(new Float32Array(16).fill(0.01))).toBe(0);
    expect(openFromWave(new Float32Array(16).fill(0.11))).toBeCloseTo(0.5, 6);
    expect(openFromWave(new Float32Array(16).fill(0.5))).toBe(1);
  });

  it("文字から口を動かし、最後まで再生したら閉じる", () => {
    const m = new Mouth();
    const sec = m.speak("あ", 10);
    expect(sec).toBeGreaterThan(0);
    expect(m.weights(10 + sec / 2).aa).toBeGreaterThan(0);
    expect(m.weights(10 + sec + 0.01)).toEqual(closed);
  });

  it("音量につなぐと、文字の口パクはやめて音量だけで「あ」を開く", () => {
    const m = new Mouth();
    m.speak("いいいい", 0);
    const analyser = {
      fftSize: 8,
      getFloatTimeDomainData: (buf: Float32Array) => buf.fill(0.5),
    } as unknown as AnalyserNode;
    m.attachAudio(analyser);
    expect(m.weights(0.1)).toEqual({ ...closed, aa: 1 });
    m.attachAudio(null);
    expect(m.weights(0.1)).toEqual(closed);
  });

  it("stop で閉じる", () => {
    const m = new Mouth();
    m.speak("ああああ", 0);
    m.stop();
    expect(m.weights(0.1)).toEqual(closed);
  });
});

describe("Gaze(視線と頭の向き)", () => {
  it("考え中は斜め上、居眠り・困りは下を見る", () => {
    const g = new Gaze(seq(0.9), seq(0.5));
    expect({ ...g.update("thinking", 0, 0.016, null, true) }).toEqual({ x: -0.7, y: 0.8 });
    expect({ ...g.update("sleeping", 0, 0.016, null, true) }).toEqual({ x: 0, y: -0.6 });
    expect({ ...g.update("error", 0, 0.016, null, true) }).toEqual({ x: 0, y: -0.6 });
  });

  it("マウスを追う。範囲は ±1.6 まで。聞いている間と、追わない設定ではこちらを見る", () => {
    const g = new Gaze(seq(0.9), seq(0.5));
    expect({ ...g.update("speaking", 0, 0.016, { x: 3, y: -0.5 }, true) }).toEqual({
      x: 1.6,
      y: -0.5,
    });
    expect({ ...g.update("listening", 0, 0.016, { x: 0.5, y: 0.5 }, true) }).toEqual({
      x: 0,
      y: 0,
    });
    expect({ ...g.update("speaking", 0, 0.016, { x: 0.5, y: 0.5 }, false) }).toEqual({
      x: 0,
      y: 0,
    });
  });

  it("待機中は 25 秒目に 2 秒ほどよそ見する", () => {
    const g = new Gaze(seq(0.9, 0), seq(0.5)); // 0.9 → 右を見る。次は 20 + 0*40 = 20 秒後
    expect(g.update("idle", 24, 0.016, null, true).x).toBe(0);
    expect(g.update("idle", 25, 0.016, null, true).x).toBeCloseTo(0.9, 10);
    expect(g.update("idle", 26.9, 0.016, null, true).x).toBeCloseTo(0.9, 10);
    expect(g.update("idle", 27, 0.016, null, true).x).toBe(0);
  });

  it("目は見る先のまわりで小さく跳ぶ(サッカード)。大きく見る先が変わったら知らせる", () => {
    const g = new Gaze(seq(0.9), seq(1, 1, 0)); // 右上へ最大まで跳び、次は 0.5 秒後
    const eyes = { ...g.update("speaking", 0, 0.016, { x: 0.2, y: 0.1 }, true) };
    expect(eyes.x).toBeCloseTo(0.25, 10);
    expect(eyes.y).toBeCloseTo(0.135, 10);
    expect(g.takeJump()).toBe(false); // 0.22 しか動いていない
    g.update("thinking", 0.1, 0.016, null, true); // 斜め上へ大きく
    expect(g.takeJump()).toBe(true);
    expect(g.takeJump()).toBe(false); // 一度読むと戻る
  });

  it("頭の向きは見る方向へ少しずつ寄る(目より遅れる)", () => {
    const g = new Gaze(seq(0.9), seq(0.5));
    g.update("thinking", 0, 0.1, null, true);
    expect(g.yaw).toBeLessThan(0); // 左
    expect(g.yaw).toBeGreaterThan(-0.7 * 0.12);
    expect(g.pitch).toBeLessThan(0); // 上を向く
  });
});

describe("Posture(呼吸・揺れ・傾き・うなずき)", () => {
  it("状態の傾き(POSE)へ滑らかに移る", () => {
    const p = new Posture(seq(0.5));
    for (let i = 0; i < 300; i++) p.update("thinking", i / 30, 1 / 30, 0, 0);
    expect(p.tilt.headZ).toBeCloseTo(POSE.thinking.headZ, 6);
    expect(p.tilt.headX).toBeCloseTo(POSE.thinking.headX, 6);
  });

  it("うなずきは 0.5 秒で下がって戻る", () => {
    const p = new Posture(seq(0.5));
    p.nod(1);
    const base = (t: number) => new Posture(seq(0.5)).update("idle", t, 0.016, 0, 0).head.x;
    expect(p.update("idle", 1.25, 0.016, 0, 0).head.x - base(1.25)).toBeCloseTo(0.11, 6);
    expect(p.update("idle", 1.6, 0.016, 0, 0).head.x).toBeCloseTo(base(1.6), 10);
  });

  it("聞き始めて 1.5 秒後に最初のうなずき", () => {
    const p = new Posture(seq(0.5));
    p.enter("listening", 10);
    const before = p.update("listening", 11.4, 0, 0, 0).head.x;
    const flat = new Posture(seq(0.5)).update("listening", 11.4, 0, 0, 0).head.x;
    expect(before).toBe(flat);
    p.update("listening", 11.5, 0, 0, 0); // ここでうなずき開始
    const during = p.update("listening", 11.75, 0, 0, 0).head.x;
    const flat2 = new Posture(seq(0.5)).update("listening", 11.75, 0, 0, 0).head.x;
    expect(during - flat2).toBeCloseTo(0.11, 6);
  });

  it("頭の向きは視線(yaw・pitch)を足す", () => {
    const a = new Posture().update("idle", 3, 0.016, 0, 0);
    const b = new Posture().update("idle", 3, 0.016, 0.05, 0.02);
    expect(b.head.y).toBe(0.05);
    expect(b.head.x - a.head.x).toBeCloseTo(0.02, 12);
  });
});

describe("faceTargets(表情の目標)", () => {
  const base = {
    emotion: "happy" as const,
    emotionWeight: 0.8,
    t: 5,
    sinceState: 5,
    blink: () => 0.3,
    mouth: () => ({ ...closed, ou: 0.4 }),
  };

  it("感情・まばたき・口が入る", () => {
    const m = faceTargets({ ...base, state: "idle" });
    expect(m.get("happy")).toBe(0.8);
    expect(m.get("sad")).toBe(0);
    expect(m.has("neutral")).toBe(false);
    expect(m.get("blink")).toBe(0.3);
    expect(m.get("ou")).toBe(0.4);
  });

  it("困りのときは控えめに悲しげ", () => {
    const m = faceTargets({ ...base, state: "error" });
    expect(m.get("sad")).toBe(0.35);
    expect(m.get("happy")).toBe(0);
  });

  it("居眠り: あくびで口を開け、そのあと目を閉じる。まばたきは呼ばない", () => {
    let blinkCalls = 0;
    const blink = () => {
      blinkCalls++;
      return 0;
    };
    const yawning = faceTargets({ ...base, state: "sleeping", sinceState: 1.2, blink });
    expect(yawnOf("sleeping", 1.2)).toBeCloseTo(1, 10);
    expect(yawning.get("aa")).toBeCloseTo(0.7, 10);
    expect(yawning.get("blink")).toBeCloseTo(0.55, 10);
    const asleep = faceTargets({ ...base, state: "sleeping", sinceState: 3, blink });
    expect(asleep.get("blink")).toBe(1);
    expect(blinkCalls).toBe(0);
  });

  it("うとうと中は目が半分以上閉じている", () => {
    const m = faceTargets({ ...base, state: "drowsy", blink: () => 0 });
    expect(m.get("blink")).toBeGreaterThanOrEqual(0.45);
  });

  it("寄せる速さ: 口は速く、感情はゆっくり、居眠りの目はゆっくり", () => {
    expect(expressionSpeed("aa", "idle")).toBe(25);
    expect(expressionSpeed("happy", "idle")).toBe(8);
    expect(expressionSpeed("blink", "idle")).toBe(60);
    expect(expressionSpeed("blink", "sleeping")).toBe(3);
  });
});

describe("outfit(衣装の部位)", () => {
  it("輪郭線のマテリアルは元の部位にまとめる。名前が無いものは「(名前なし)」", () => {
    expect(partNameOf({ name: "Skirt (Outline)" })).toBe("Skirt");
    expect(partNameOf({ name: "Skirt" })).toBe("Skirt");
    expect(partNameOf({ name: " " })).toBe("(名前なし)");
  });

  it("部位ごとに集めて、隠した部位だけ消す(輪郭線も一緒に)", () => {
    const skirt = new THREE.MeshBasicMaterial({ name: "Skirt" });
    const outline = new THREE.MeshBasicMaterial({ name: "Skirt (Outline)" });
    const body = new THREE.MeshBasicMaterial({ name: "Body" });
    const root = new THREE.Group();
    root.add(new THREE.Mesh(new THREE.BufferGeometry(), [skirt, outline]));
    root.add(new THREE.Mesh(new THREE.BufferGeometry(), body));
    root.add(new THREE.Mesh(new THREE.BufferGeometry(), skirt)); // 同じマテリアルは1回だけ
    const parts = collectParts(root);
    expect([...parts.keys()]).toEqual(["Skirt", "Body"]);
    expect(parts.get("Skirt")).toEqual([skirt, outline]);

    applyHiddenParts(parts, ["Skirt", "モデルに無い部位"]);
    expect([skirt.visible, outline.visible, body.visible]).toEqual([false, false, true]);
    applyHiddenParts(parts, []);
    expect([skirt.visible, outline.visible, body.visible]).toEqual([true, true, true]);
  });
});
