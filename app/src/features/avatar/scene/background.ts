/**
 * アバター窓の背景の「値」を決める部品(ADR 0122 PR3)。計算だけで three.js を知らない。
 * three.js の背景に当てるのは stageBackground.ts。
 *
 * 背景は 2 つのモード:
 *   - 透明モード(既定): 今までどおり、デスクトップの上に体だけ立つ。クリック透過も今までどおり
 *   - 部屋モード: 角を丸めた小窓の中に背景ごと描く。クリック透過はしない(見えている所は触れる)
 * 部屋の中身は段階で増やす。PR3 は単色・グラデーション・画像、PR4 で HDRI と glTF の部屋を足す。
 */

export type BackgroundMode = "transparent" | "room";
export type RoomKind = "solid" | "gradient" | "image";

export const ROOM_KINDS: readonly RoomKind[] = ["solid", "gradient", "image"];

/** 知らない値は透明モード(今までの見た目) */
export function toBackgroundMode(value: string): BackgroundMode {
  return value === "room" ? "room" : "transparent";
}

/** 知らない値(PR4 の種類を入れた設定を古い版で開いたときなど)はグラデーション */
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
