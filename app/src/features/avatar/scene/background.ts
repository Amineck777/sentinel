/**
 * アバター窓の背景の「値」を決める部品(ADR 0122 PR3)。計算だけで three.js を知らない。
 * three.js の背景に当てるのは stageBackground.ts。
 *
 * 背景は 2 つのモード:
 *   - 透明モード(既定): 今までどおり、デスクトップの上に体だけ立つ。クリック透過も今までどおり
 *   - 部屋モード: 角を丸めた小窓の中に背景ごと描く。クリック透過はしない(見えている所は触れる)
 * 部屋の中身は段階で増やした。PR3 で単色・グラデーション・画像、PR4 で HDRI と glTF の部屋。
 * 画像・HDRI・glTF はどれも「背景のファイル」1 つで持ち、種類はファイルの拡張子から決める(kindForFile)。
 */

export type BackgroundMode = "transparent" | "room";
export type RoomKind = "solid" | "gradient" | "image" | "hdri" | "glb";

export const ROOM_KINDS: readonly RoomKind[] = ["solid", "gradient", "image", "hdri", "glb"];
/** ファイルを使う種類 */
export const FILE_KINDS: readonly RoomKind[] = ["image", "hdri", "glb"];

/** 知らない値は透明モード(今までの見た目) */
export function toBackgroundMode(value: string): BackgroundMode {
  return value === "room" ? "room" : "transparent";
}

/** 知らない値(手で書き換えた設定など)はグラデーション */
export function toRoomKind(value: string): RoomKind {
  return (ROOM_KINDS as readonly string[]).includes(value) ? (value as RoomKind) : "gradient";
}

/** 部屋の色の初めの値(上・下)。やわらかい灰青のグラデーション。Rust の settings.rs と同じ */
export const DEFAULT_ROOM_COLORS: [string, string] = ["#dfe6f0", "#8e9bb3"];

/** "#rrggbb" か。違えば初めの色を使う */
export function toRoomColors(colors: unknown): [string, string] {
  const ok = (c: unknown): c is string => typeof c === "string" && /^#[0-9a-fA-F]{6}$/.test(c);
  if (!Array.isArray(colors)) return [...DEFAULT_ROOM_COLORS];
  const [a, b] = colors as unknown[];
  return [ok(a) ? a : DEFAULT_ROOM_COLORS[0], ok(b) ? b : DEFAULT_ROOM_COLORS[1]];
}

/** 背景の画像として読める拡張子(Rust の room.rs と同じ。小文字で比べる) */
export const IMAGE_EXTENSIONS = ["png", "jpg", "jpeg", "webp"] as const;
/** 背景のファイルとして読める拡張子すべて(画像・HDRI・glTF の部屋)。歯車のファイル選びと room.rs で同じ */
export const ROOM_FILE_EXTENSIONS = [...IMAGE_EXTENSIONS, "hdr", "glb"] as const;

/** ファイルの拡張子から種類を決める。読めない拡張子なら null */
export function kindForFile(path: string): RoomKind | null {
  const ext = path.split(".").pop()?.toLowerCase() ?? "";
  if ((IMAGE_EXTENSIONS as readonly string[]).includes(ext)) return "image";
  if (ext === "hdr") return "hdri";
  if (ext === "glb") return "glb";
  return null;
}

/** 画像の長い辺の上限(px)。これより大きい画像は縮めてから GPU に渡す(VRAM を食わないように) */
export const MAX_IMAGE_SIDE = 2048;

/** 画像を MAX_IMAGE_SIDE に収める大きさ。収まっていれば null(縮めなくてよい) */
export function fitImageSize(
  width: number,
  height: number,
): { width: number; height: number } | null {
  const long = Math.max(width, height);
  if (long <= MAX_IMAGE_SIDE) return null;
  const k = MAX_IMAGE_SIDE / long;
  return { width: Math.max(1, Math.round(width * k)), height: Math.max(1, Math.round(height * k)) };
}

/**
 * 画像を窓いっぱいに「切り取って」合わせる(CSS の background-size: cover と同じ)。
 * 画像の縦横比を保ったまま窓を覆い、はみ出した分を左右(または上下)から同じだけ切る。
 * 戻り値はテクスチャの repeat(何割を使うか)と offset(どこから使うか)
 */
export function coverUv(
  imageAspect: number,
  viewAspect: number,
): { repeat: [number, number]; offset: [number, number] } {
  if (!(imageAspect > 0) || !(viewAspect > 0)) return { repeat: [1, 1], offset: [0, 0] };
  if (imageAspect > viewAspect) {
    // 画像のほうが横長: 左右を切る
    const r = viewAspect / imageAspect;
    return { repeat: [r, 1], offset: [(1 - r) / 2, 0] };
  }
  // 画像のほうが縦長: 上下を切る
  const r = imageAspect / viewAspect;
  return { repeat: [1, r], offset: [0, (1 - r) / 2] };
}

/**
 * 照明に合わせた背景の明るさ(0〜1)。夜は部屋ごと暗く見せる(設計案「時計連動の照明は部屋モードでも効く」)。
 * 昼の光(主光源 3.0・環境光 1.2)で 1、そこから光の量に合わせて下げる。暗くしすぎない下限つき
 */
export function backgroundBrightness(keyIntensity: number, ambientIntensity: number): number {
  const day = 3.0 + 1.2;
  const k = (keyIntensity + ambientIntensity) / day;
  return Math.min(1, Math.max(0.45, k));
}

// --- 素材の大きさの歯止め(PR4)。VRAM 8GB を LLM と分け合うので、大きすぎる素材は読まない・縮める ---

/** HDRI の横幅の上限(px)。超えたら縮める(2K。360 度の写真でも背景には十分) */
export const MAX_HDRI_WIDTH = 2048;
/** glTF の部屋の三角形の上限。アバター(6 万ほど)の 5 倍 */
export const MAX_ROOM_TRIANGLES = 300_000;
/** glTF の部屋のテクスチャの合計(VRAM の見積もり、バイト)の上限 */
export const MAX_ROOM_TEXTURE_BYTES = 256 * 1024 * 1024;

/** テクスチャ 1 枚が VRAM で使う大きさの見積もり。RGBA 8bit、縮小版(ミップマップ)で 4/3 倍 */
export function textureBytes(width: number, height: number): number {
  return Math.round(width * height * 4 * (4 / 3));
}

/** glTF の部屋を読んでよいか。だめなら理由(歯車と試験パネルに出す)、よければ null */
export function roomBudgetProblem(triangles: number, texBytes: number): string | null {
  if (triangles > MAX_ROOM_TRIANGLES) {
    return `部屋の三角形が多すぎます(${triangles.toLocaleString()} 個。${MAX_ROOM_TRIANGLES.toLocaleString()} 個まで)`;
  }
  if (texBytes > MAX_ROOM_TEXTURE_BYTES) {
    const mb = (b: number) => Math.round(b / 1024 / 1024);
    return `部屋のテクスチャが大きすぎます(約 ${mb(texBytes)} MB。${mb(MAX_ROOM_TEXTURE_BYTES)} MB まで)`;
  }
  return null;
}

/**
 * RGBA の浮動小数の画像(HDRI)を、f×f 画素ずつ平均して縮める。横幅が MAX_HDRI_WIDTH 以下になる f を呼ぶ側で決める
 * @returns 縮めた画素と大きさ
 */
export function downsampleRgba(
  data: Float32Array,
  width: number,
  height: number,
  f: number,
): { data: Float32Array; width: number; height: number } {
  if (f <= 1) return { data, width, height };
  const w2 = Math.floor(width / f);
  const h2 = Math.floor(height / f);
  const out = new Float32Array(w2 * h2 * 4);
  const n = f * f;
  for (let y = 0; y < h2; y++) {
    for (let x = 0; x < w2; x++) {
      const o = (y * w2 + x) * 4;
      for (let dy = 0; dy < f; dy++) {
        for (let dx = 0; dx < f; dx++) {
          const i = ((y * f + dy) * width + (x * f + dx)) * 4;
          out[o] += data[i];
          out[o + 1] += data[i + 1];
          out[o + 2] += data[i + 2];
          out[o + 3] += data[i + 3];
        }
      }
      out[o] /= n;
      out[o + 1] /= n;
      out[o + 2] /= n;
      out[o + 3] /= n;
    }
  }
  return { data: out, width: w2, height: h2 };
}

/** 横幅を MAX_HDRI_WIDTH 以下にする縮め方(何画素を 1 つにまとめるか) */
export function hdriShrinkFactor(width: number): number {
  return Math.max(1, Math.ceil(width / MAX_HDRI_WIDTH));
}

/**
 * HDRI の上半分(空)と下半分(床)の平均の色を、環境光の空の色・床の色にする(0xRRGGBB)。
 * トゥーン調(MToon)は映り込み(環境マップ)を使わないので、HDRI の雰囲気は環境光の色で伝える。
 * 明るさは照明のプリセットに任せ、ここでは色味だけ取り出す(いちばん明るい成分を 1 にして、白へ 3 割寄せる)
 */
export function hdriAmbientColors(
  data: Float32Array,
  width: number,
  height: number,
): { sky: number; ground: number } {
  const mean = (y0: number, y1: number): [number, number, number] => {
    let r = 0;
    let g = 0;
    let b = 0;
    let n = 0;
    for (let y = y0; y < y1; y++) {
      for (let x = 0; x < width; x++) {
        const i = (y * width + x) * 4;
        r += data[i];
        g += data[i + 1];
        b += data[i + 2];
        n++;
      }
    }
    return n ? [r / n, g / n, b / n] : [1, 1, 1];
  };
  const toHex = ([r, g, b]: [number, number, number]) => {
    const m = Math.max(r, g, b, 1e-6);
    const c = (v: number) => Math.round((0.7 * (v / m) + 0.3) * 255);
    return (c(r) << 16) | (c(g) << 8) | c(b);
  };
  const half = Math.floor(height / 2);
  return { sky: toHex(mean(0, half)), ground: toHex(mean(half, height)) };
}
