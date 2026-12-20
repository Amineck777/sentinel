import { describe, expect, it } from "vitest";
import {
  dashOffset,
  detailLines,
  modelSpills,
  RING_CIRC,
  ringsFrom,
  speedBadge,
  type Vitals,
} from "./vitalsMath";

// テスト用の様子(既定はふつうの値。必要な所だけ上書きする)
function vitals(patch: Partial<Vitals> = {}): Vitals {
  return {
    poll_sec: 2,
    warn_percent: 80,
    cpu: { percent: 20 },
    ram: { percent: 50, used_gb: 16, total_gb: 32 },
    gpu: { percent: 40, name: "RTX 4060 Ti", temp_c: 55 },
    vram: { percent: 70, used_gb: 5.6, total_gb: 8 },
    gpu_note: null,
    model: { name: "eva", loaded: true, gpu_percent: 100 },
    speed: { first_char_sec: 1.2, tokens_per_sec: 31.4, turns: 5 },
    at: "2026-12-21T00:00:00+00:00",
    ...patch,
  };
}

describe("dashOffset", () => {
  it("0% は全部空き、100% は全部塗る、範囲外は切り詰める", () => {
    expect(dashOffset(0)).toBeCloseTo(RING_CIRC);
    expect(dashOffset(100)).toBeCloseTo(0);
    expect(dashOffset(50)).toBeCloseTo(RING_CIRC / 2);
    expect(dashOffset(150)).toBeCloseTo(0);
    expect(dashOffset(null)).toBeCloseTo(RING_CIRC);
  });
});

describe("ringsFrom", () => {
  it("4つのリングを CPU→RAM→GPU→VRAM の順に出す", () => {
    expect(ringsFrom(vitals()).map((r) => r.id)).toEqual(["cpu", "ram", "gpu", "vram"]);
    expect(ringsFrom(vitals()).every((r) => r.tone === "ok")).toBe(true);
  });

  it("warn_percent 以上は琥珀", () => {
    const rings = ringsFrom(vitals({ cpu: { percent: 85 } }));
    expect(rings[0].tone).toBe("warn");
  });

  it("モデルが CPU にはみ出すと VRAM が赤(割合より優先)", () => {
    const v = vitals({ model: { name: "eva", loaded: true, gpu_percent: 72 } });
    expect(modelSpills(v)).toBe(true);
    expect(ringsFrom(v)[3].tone).toBe("spill");
  });

  it("読み込み前のモデルは、はみ出しと見なさない", () => {
    const v = vitals({ model: { name: "eva", loaded: false, gpu_percent: null } });
    expect(modelSpills(v)).toBe(false);
  });

  it("GPU が読めない PC では GPU・VRAM を none にする", () => {
    const rings = ringsFrom(vitals({ gpu: null, vram: null, gpu_note: "no_gpu" }));
    expect(rings[2]).toMatchObject({ percent: null, tone: "none" });
    expect(rings[3]).toMatchObject({ percent: null, tone: "none" });
  });
});

describe("detailLines / speedBadge", () => {
  it("モデルの載り方と返事の速さを添える", () => {
    const lines = detailLines(vitals({ model: { name: "eva", loaded: true, gpu_percent: 72 } }));
    expect(lines.some((l) => l.includes("GPU に 72%"))).toBe(true);
    expect(lines.some((l) => l.includes("31 トークン/秒"))).toBe(true);
    expect(speedBadge(vitals())).toBe("31 t/s");
  });

  it("GPU が読めない理由を書く", () => {
    const lines = detailLines(vitals({ gpu: null, vram: null, gpu_note: "nvml_missing" }));
    expect(lines.some((l) => l.includes("nvidia-ml-py"))).toBe(true);
  });

  it("返事がまだ無ければ速さは出さない", () => {
    expect(speedBadge(vitals({ speed: null }))).toBe("");
  });
});
