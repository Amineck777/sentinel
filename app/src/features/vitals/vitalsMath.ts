/**
 * PC の様子(ADR 0128 PR3)の計算。React を知らない純粋な関数だけを置く(テストしやすくするため)。
 *
 * コアの GET /v1/system/vitals の答えから、チャット窓の帯に出す4つのリング
 * (CPU・RAM・GPU・VRAM)と、マウスを乗せたときの詳しい説明を作る。
 */

/** コアが返す1回分の様子。読めない項目は null(NVIDIA でない PC の GPU など) */
export type Vitals = {
  poll_sec: number;
  warn_percent: number;
  cpu: { percent: number } | null;
  ram: { percent: number; used_gb: number; total_gb: number } | null;
  gpu: { percent: number; name: string | null; temp_c: number | null } | null;
  vram: { percent: number; used_gb: number; total_gb: number } | null;
  /** GPU が読めない理由: off(config でオフ)/ nvml_missing(ライブラリが無い)/ no_gpu */
  gpu_note: string | null;
  /** 今のモデルが読み込まれているか・GPU に何割載っているか。Ollama 以外では null */
  model: { name: string; loaded: boolean; gpu_percent: number | null } | null;
  /** 直近の返事の速さ(中央値)。まだ返事が無ければ null */
  speed: { first_char_sec: number | null; tokens_per_sec: number | null; turns: number } | null;
  at: string;
};

/**
 * リングの色の段階。
 * - ok   … ふつう(テーマの色)
 * - warn … warn_percent 以上(琥珀)
 * - spill… モデルが VRAM に載り切らず、一部が CPU で動いている(赤)。VRAM のリングにだけ付く
 * - none … 読めない(灰色で「—」)
 */
export type Tone = "ok" | "warn" | "spill" | "none";

export type Ring = {
  id: "cpu" | "ram" | "gpu" | "vram";
  label: string;
  /** 0〜100。読めなければ null */
  percent: number | null;
  tone: Tone;
};

/** リングの円周(半径 RING_R の円)。stroke-dasharray に使う */
export const RING_R = 7;
export const RING_CIRC = 2 * Math.PI * RING_R;

/** 割合(0〜100)を、円周のうち「埋まっていない長さ」(stroke-dashoffset)にする */
export function dashOffset(percent: number | null): number {
  if (percent == null || !Number.isFinite(percent)) return RING_CIRC; // 何も塗らない
  const p = Math.min(100, Math.max(0, percent));
  return RING_CIRC * (1 - p / 100);
}

/** モデルが CPU にはみ出しているか(読み込み済みで、GPU に載っている割合が 100 未満) */
export function modelSpills(v: Vitals): boolean {
  const m = v.model;
  return !!m && m.loaded && m.gpu_percent != null && m.gpu_percent < 100;
}

function toneOf(percent: number | null, warn: number): Tone {
  if (percent == null) return "none";
  return percent >= warn ? "warn" : "ok";
}

/** 4つのリング。順番は CPU → RAM → GPU → VRAM(左から) */
export function ringsFrom(v: Vitals): Ring[] {
  const warn = v.warn_percent;
  const vramPct = v.vram?.percent ?? null;
  return [
    {
      id: "cpu",
      label: "CPU",
      percent: v.cpu?.percent ?? null,
      tone: toneOf(v.cpu?.percent ?? null, warn),
    },
    {
      id: "ram",
      label: "RAM",
      percent: v.ram?.percent ?? null,
      tone: toneOf(v.ram?.percent ?? null, warn),
    },
    {
      id: "gpu",
      label: "GPU",
      percent: v.gpu?.percent ?? null,
      tone: toneOf(v.gpu?.percent ?? null, warn),
    },
    {
      id: "vram",
      label: "VRAM",
      percent: vramPct,
      // はみ出しは返事が目に見えて遅くなるので、割合より優先して赤くする
      tone: modelSpills(v) ? "spill" : toneOf(vramPct, warn),
    },
  ];
}

const GPU_NOTES: Record<string, string> = {
  off: "GPU は読まない設定です(config.yaml の vitals.gpu)",
  nvml_missing: "GPU を読む部品(nvidia-ml-py)が入っていません",
  no_gpu: "NVIDIA の GPU が見つかりません",
};

function pct(n: number): string {
  return `${Math.round(n)}%`;
}

/**
 * マウスを乗せたときの説明(複数行)。title 属性にそのまま入れる。
 * 「返事が遅いのは何のせいか」を読み取れるよう、モデルの載り方と返事の速さも添える。
 */
export function detailLines(v: Vitals): string[] {
  const lines: string[] = [];
  if (v.cpu) lines.push(`CPU ${pct(v.cpu.percent)}`);
  if (v.ram)
    lines.push(
      `RAM ${pct(v.ram.percent)}(${v.ram.used_gb.toFixed(1)} / ${v.ram.total_gb.toFixed(1)} GB)`,
    );
  if (v.gpu) {
    const temp = v.gpu.temp_c != null ? `・${v.gpu.temp_c}℃` : "";
    lines.push(`GPU ${pct(v.gpu.percent)}${temp}${v.gpu.name ? `(${v.gpu.name})` : ""}`);
  }
  if (v.vram)
    lines.push(
      `VRAM ${pct(v.vram.percent)}(${v.vram.used_gb.toFixed(1)} / ${v.vram.total_gb.toFixed(1)} GB)`,
    );
  if (!v.gpu && v.gpu_note) lines.push(GPU_NOTES[v.gpu_note] ?? "GPU は読めません");
  const m = v.model;
  if (m) {
    if (!m.loaded) lines.push(`モデル ${m.name}: まだ読み込まれていません(次の返事で読み込みます)`);
    else if (m.gpu_percent == null) lines.push(`モデル ${m.name}: 読み込み済み`);
    else if (m.gpu_percent < 100)
      lines.push(`モデル ${m.name}: GPU に ${m.gpu_percent}%(残りは CPU で動くので遅くなります)`);
    else lines.push(`モデル ${m.name}: 全部 GPU に載っています`);
  }
  const s = v.speed;
  if (s) {
    const parts: string[] = [];
    if (s.first_char_sec != null) parts.push(`最初の字まで ${s.first_char_sec.toFixed(1)} 秒`);
    if (s.tokens_per_sec != null) parts.push(`${s.tokens_per_sec.toFixed(0)} トークン/秒`);
    if (parts.length) lines.push(`返事の速さ(直近 ${s.turns} 回): ${parts.join("・")}`);
  }
  return lines;
}

/** 帯の右に小さく出す返事の速さ(例「30 t/s」)。無ければ空文字 */
export function speedBadge(v: Vitals): string {
  const t = v.speed?.tokens_per_sec;
  return t != null ? `${Math.round(t)} t/s` : "";
}
