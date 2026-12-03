// 待機中の「生きている感じ」(重心移動・ときどきの仕草)のテスト(ADR 0121 PR2)
import { describe, expect, it } from "vitest";
import { Blinker } from "../blink";
import { IDLE_ACTION_GAP, IDLE_ACTIONS, IdleLife, WEIGHT_SHIFT } from "./idleLife";

const seq = (...values: number[]) => {
  let i = 0;
  return () => values[Math.min(i++, values.length - 1)];
};

/** t0 から t1 まで 1/30 秒刻みで進める */
function run(
  life: IdleLife,
  state: Parameters<IdleLife["update"]>[0],
  t0: number,
  t1: number,
  busy = false,
) {
  let f = life.update(state, t0, 0, busy);
  for (let t = t0; t < t1; t += 1 / 30) f = life.update(state, t, 1 / 30, busy);
  return f;
}

describe("IdleLife(ときどきの仕草)", () => {
  it("待機が続くと、間隔の最短(30 秒)を過ぎてから仕草が始まり、終わると目標の差し替えが消える", () => {
    const life = new IdleLife(seq(0)); // 間隔はいつも最短、選ぶのは最初の候補
    expect(run(life, "idle", 0, IDLE_ACTION_GAP.min - 1).playing).toBeNull();
    const f = run(life, "idle", IDLE_ACTION_GAP.min - 1, IDLE_ACTION_GAP.min + 0.5);
    expect(f.playing).toBe("hair");
    expect(f.right).toBeDefined(); // 右手を髪へ
    const end = IDLE_ACTIONS.hair.steps.at(-1)!.t;
    const after = run(life, "idle", IDLE_ACTION_GAP.min + 0.5, IDLE_ACTION_GAP.min + end + 0.1);
    expect(after.playing).toBeNull();
    expect(after.right).toBeUndefined();
  });

  it("続けて同じ仕草は選ばない", () => {
    const life = new IdleLife(seq(0));
    life.play("hair", 0);
    run(life, "idle", 0, 1);
    // 次の仕草: 直前の hair を除いた候補から選ぶ
    const f = run(life, "idle", 1, 1 + IDLE_ACTION_GAP.max + 1);
    expect(f.playing === null || f.playing !== "hair").toBe(true);
  });

  it("話し中・考え中では仕草を出さない。触れ合いの最中(busy)も出さない", () => {
    expect(run(new IdleLife(seq(0)), "speaking", 0, 100).playing).toBeNull();
    expect(run(new IdleLife(seq(0)), "thinking", 0, 100).playing).toBeNull();
    expect(run(new IdleLife(seq(0)), "idle", 0, 100, true).playing).toBeNull();
  });

  it("うとうとでは、あくびか伸びを選ぶ", () => {
    const f = run(new IdleLife(seq(0)), "drowsy", 0, IDLE_ACTION_GAP.min + 0.5);
    expect(["yawn", "stretch"]).toContain(f.playing);
  });

  it("歯車でオフにすると仕草は出ないが、重心移動は続く", () => {
    const life = new IdleLife(seq(0));
    life.enabled = false;
    const f = run(life, "idle", 0, 100);
    expect(f.playing).toBeNull();
    expect(Math.abs(f.hipsZ)).toBeGreaterThan(WEIGHT_SHIFT.hipsZ * 0.5);
  });
});

describe("IdleLife(重心移動)", () => {
  it("20〜40 秒ごとに、体重を乗せる足を入れ替える", () => {
    const life = new IdleLife(seq(0)); // 間隔はいつも最短の 20 秒
    const a = run(life, "idle", 0, 10).hipsZ;
    const b = run(life, "idle", 10, 30).hipsZ;
    expect(Math.sign(a)).not.toBe(Math.sign(b));
    expect(Math.abs(b)).toBeLessThanOrEqual(WEIGHT_SHIFT.hipsZ + 1e-9);
  });

  it("居眠り中は腰をまっすぐに戻す", () => {
    const life = new IdleLife(seq(0));
    run(life, "idle", 0, 10);
    expect(Math.abs(run(life, "sleeping", 10, 20).hipsZ)).toBeLessThan(0.001);
  });
});

describe("Blinker.trigger(視線が大きく動いたときのまばたき)", () => {
  it("すぐに閉じ始める。まばたきの最中や、次のまばたきが近いときは何もしない", () => {
    const b = new Blinker(seq(0.5));
    b.trigger(0.5); // 最初のまばたきは 2 秒。まだ遠いので今すぐ閉じる
    expect(b.weight(0.5 + 0.075)).toBeCloseTo(1, 5);
    const c = new Blinker(seq(0.5));
    c.trigger(1.8); // 次のまばたき(2 秒)まで 0.2 秒しかない
    expect(c.weight(1.85)).toBe(0);
  });
});
