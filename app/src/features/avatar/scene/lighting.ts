/**
 * アバター窓の照明の「値」を決める部品(ADR 0122 PR1)。計算だけで three.js を知らない。
 * three.js の光に当てるのは stageLights.ts。
 *
 * 光は 3 つだけにしている(主光源の平行光 + 空と床の 2 色の環境光 + 足元の丸影)。
 * 光を増やすほど描画が重くなり、トゥーン調(MToon)の顔は光が多いと影が汚れやすいため。
 *
 * 選べるのは「時計に合わせる(既定)」「朝」「昼」「夕」「夜」「自分で調整」の 6 つ。
 * 時計に合わせるときは、境目の前後 30 分で 2 つのプリセットを混ぜて、ぱっと変わらないようにする。
 */

/** 歯車で選ぶ照明。保存は文字列なので、読むときは toLightPreset で確かめる */
export type LightPreset = "auto" | "morning" | "day" | "evening" | "night" | "custom";
/** 時間帯のプリセット(auto と custom を除いたもの) */
export type TimeOfDay = "morning" | "day" | "evening" | "night";

export const LIGHT_PRESETS: readonly LightPreset[] = [
  "auto",
  "morning",
  "day",
  "evening",
  "night",
  "custom",
];

/** 知らない値(古い設定・手で書き換えた設定)は「時計に合わせる」にする */
export function toLightPreset(value: string): LightPreset {
  return (LIGHT_PRESETS as readonly string[]).includes(value) ? (value as LightPreset) : "auto";
}

/**
 * 歯車の「自分で調整」で変えられる値。Rust の settings.rs の LightCustom と同じ形
 * (名前は JSON の camelCase)
 */
export type LightCustom = {
  /** 主光源の明るさ(three.js の強さ。今までの固定値は π ≒ 3.14) */
  keyIntensity: number;
  /** 主光源の左右の向き(度)。0 = カメラの側(正面)、+ = 画面の右から */
  keyAzimuth: number;
  /** 主光源の高さ(度)。0 = 真横、90 = 真上 */
  keyElevation: number;
  /** 主光源の色味(色温度 K)。小さいほど橙、大きいほど青白い */
  keyKelvin: number;
  /** 環境光の明るさ */
  ambientIntensity: number;
};

/** 光の値ひとそろい。プリセットはこれを持ち、時計連動ではこれ同士を混ぜる */
export type LightParams = LightCustom & {
  /** 環境光の空の色(上から当たる色)。0xRRGGBB */
  skyColor: number;
  /** 環境光の床の色(下から当たる色)。0xRRGGBB */
  groundColor: number;
};

/**
 * 時間帯のプリセット。見た目を変えたいときはここを直す(MAINTENANCE.md「アバターの舞台」)。
 * 昼は今までの見た目(斜め右上からの白い光)に近づけてある
 */
export const TIME_PRESETS: Record<TimeOfDay, LightParams> = {
  // 朝: 少し低い左からの、やや暖かい白。空は青み
  morning: {
    keyIntensity: 2.7,
    keyAzimuth: -40,
    keyElevation: 22,
    keyKelvin: 5000,
    ambientIntensity: 1.1,
    skyColor: 0xd6e4ff,
    groundColor: 0xc9bcae,
  },
  // 昼: 高い右上からの白。いちばん明るい
  day: {
    keyIntensity: 3.0,
    keyAzimuth: 35,
    keyElevation: 40,
    keyKelvin: 6000,
    ambientIntensity: 1.2,
    skyColor: 0xf2f5ff,
    groundColor: 0xc8c0b8,
  },
  // 夕: 低い右横からの橙。全体は少し暗い
  evening: {
    keyIntensity: 2.6,
    keyAzimuth: 65,
    keyElevation: 10,
    keyKelvin: 3800,
    ambientIntensity: 0.85,
    skyColor: 0xffdcc8,
    groundColor: 0x8a7480,
  },
  // 夜: 正面寄りの暖かい室内灯。暗めだが、顔は見える明るさを残す(下の LIGHT_FLOOR)
  night: {
    keyIntensity: 1.5,
    keyAzimuth: 15,
    keyElevation: 30,
    keyKelvin: 4200,
    ambientIntensity: 0.6,
    skyColor: 0x9aa6d8,
    groundColor: 0x4a4258,
  },
};

/** どの設定でも、これより暗くはしない(夜や自分で調整したときに顔が見えなくなるのを防ぐ) */
export const LIGHT_FLOOR = { keyIntensity: 0.8, ambientIntensity: 0.3 } as const;

/** 「自分で調整」の初めの値 = 昼の値(Rust の LightCustom::default と同じ) */
export const DEFAULT_LIGHT_CUSTOM: LightCustom = {
  keyIntensity: TIME_PRESETS.day.keyIntensity,
  keyAzimuth: TIME_PRESETS.day.keyAzimuth,
  keyElevation: TIME_PRESETS.day.keyElevation,
  keyKelvin: TIME_PRESETS.day.keyKelvin,
  ambientIntensity: TIME_PRESETS.day.ambientIntensity,
};

/** 時計連動の時間割(分)。朝 6:00〜 / 昼 10:00〜 / 夕 16:00〜 / 夜 19:00〜 */
const SCHEDULE: { at: number; tod: TimeOfDay }[] = [
  { at: 6 * 60, tod: "morning" },
  { at: 10 * 60, tod: "day" },
  { at: 16 * 60, tod: "evening" },
  { at: 19 * 60, tod: "night" },
];
/** 境目の前後この分数で、前後のプリセットを混ぜる */
export const BLEND_MINUTES = 30;

/** その時刻(0:00 からの分)の時間帯。境目ちょうどは新しいほう */
export function timeOfDayAt(minutes: number): TimeOfDay {
  const m = ((minutes % 1440) + 1440) % 1440;
  let tod: TimeOfDay = "night"; // 0:00〜6:00 は前の日の夜の続き
  for (const s of SCHEDULE) if (m >= s.at) tod = s.tod;
  return tod;
}

/**
 * その時刻の光。境目の前後 BLEND_MINUTES 分は、前の時間帯から次の時間帯へ少しずつ混ぜる
 * (例: 9:30 は朝 100%、10:00 は朝と昼が半分ずつ、10:30 で昼 100%)
 */
export function lightForTime(minutes: number): LightParams {
  const m = ((minutes % 1440) + 1440) % 1440;
  for (let i = 0; i < SCHEDULE.length; i++) {
    const s = SCHEDULE[i];
    const prev = SCHEDULE[(i + SCHEDULE.length - 1) % SCHEDULE.length].tod;
    const d = m - s.at;
    if (Math.abs(d) <= BLEND_MINUTES) {
      const f = (d + BLEND_MINUTES) / (2 * BLEND_MINUTES);
      return mixLight(TIME_PRESETS[prev], TIME_PRESETS[s.tod], f);
    }
  }
  return { ...TIME_PRESETS[timeOfDayAt(m)] };
}

/**
 * 設定から、いま当てる光を決める。
 * - auto: 時計に合わせる / custom: 自分で調整した値(色は昼のものを使う) / それ以外: そのプリセット
 * どれでも LIGHT_FLOOR より暗くはしない
 */
export function resolveLight(preset: LightPreset, custom: LightCustom, now: Date): LightParams {
  let p: LightParams;
  if (preset === "auto") p = lightForTime(now.getHours() * 60 + now.getMinutes());
  else if (preset === "custom") p = { ...TIME_PRESETS.day, ...sanitizeCustom(custom) };
  else p = { ...TIME_PRESETS[preset] };
  p.keyIntensity = Math.max(p.keyIntensity, LIGHT_FLOOR.keyIntensity);
  p.ambientIntensity = Math.max(p.ambientIntensity, LIGHT_FLOOR.ambientIntensity);
  return p;
}

/** 歯車のスライダーの範囲(SettingsPanel と同じ)。手で書き換えた設定もこの中に収める */
export const CUSTOM_RANGE: Record<keyof LightCustom, { min: number; max: number }> = {
  keyIntensity: { min: 0.8, max: 5 },
  keyAzimuth: { min: -90, max: 90 },
  keyElevation: { min: 0, max: 80 },
  keyKelvin: { min: 2700, max: 6500 },
  ambientIntensity: { min: 0.3, max: 2 },
};

/** 自分で調整した値を範囲に収める。数でない値は昼の値に戻す */
export function sanitizeCustom(c: Partial<LightCustom>): LightCustom {
  const out = { ...DEFAULT_LIGHT_CUSTOM };
  for (const key of Object.keys(CUSTOM_RANGE) as (keyof LightCustom)[]) {
    const v = c[key];
    if (typeof v === "number" && Number.isFinite(v)) {
      const { min, max } = CUSTOM_RANGE[key];
      out[key] = Math.min(max, Math.max(min, v));
    }
  }
  return out;
}

/** 2 つの光を f(0〜1)で混ぜる。色は赤・緑・青ごとに混ぜる */
export function mixLight(a: LightParams, b: LightParams, f: number): LightParams {
  const t = Math.min(1, Math.max(0, f));
  const lerp = (x: number, y: number) => x + (y - x) * t;
  return {
    keyIntensity: lerp(a.keyIntensity, b.keyIntensity),
    keyAzimuth: lerp(a.keyAzimuth, b.keyAzimuth),
    keyElevation: lerp(a.keyElevation, b.keyElevation),
    keyKelvin: lerp(a.keyKelvin, b.keyKelvin),
    ambientIntensity: lerp(a.ambientIntensity, b.ambientIntensity),
    skyColor: mixColor(a.skyColor, b.skyColor, t),
    groundColor: mixColor(a.groundColor, b.groundColor, t),
  };
}

function mixColor(a: number, b: number, t: number): number {
  const ch = (c: number, shift: number) => (c >> shift) & 0xff;
  const mix = (shift: number) => Math.round(ch(a, shift) + (ch(b, shift) - ch(a, shift)) * t);
  return (mix(16) << 16) | (mix(8) << 8) | mix(0);
}

/**
 * 主光源の向き(光が来る方向の単位ベクトル)。体は +Z(カメラの側)を向いて立っているので、
 * 方位 0 度 = +Z、+ は +X(画面の右)へ回る
 */
export function keyDirection(azimuthDeg: number, elevationDeg: number): [number, number, number] {
  const az = (azimuthDeg * Math.PI) / 180;
  const el = (elevationDeg * Math.PI) / 180;
  return [Math.sin(az) * Math.cos(el), Math.sin(el), Math.cos(az) * Math.cos(el)];
}

/**
 * 色温度(K)を RGB(各 0〜1)にする。Tanner Helland の近似式。
 * 6500K 前後でほぼ白、それより小さいと橙になる
 */
export function kelvinToRgb(kelvin: number): [number, number, number] {
  const t = Math.min(40000, Math.max(1000, kelvin)) / 100;
  let r: number;
  let g: number;
  let b: number;
  if (t <= 66) {
    r = 255;
    g = 99.4708025861 * Math.log(t) - 161.1195681661;
    b = t <= 19 ? 0 : 138.5177312231 * Math.log(t - 10) - 305.0447927307;
  } else {
    r = 329.698727446 * Math.pow(t - 60, -0.1332047592);
    g = 288.1221695283 * Math.pow(t - 60, -0.0755148492);
    b = 255;
  }
  const c = (v: number) => Math.min(255, Math.max(0, v)) / 255;
  return [c(r), c(g), c(b)];
}
