/**
 * アバター窓のカメラの「値」を決める部品(ADR 0122 PR2)。計算だけで three.js を知らない。
 * three.js のカメラに当てるのは avatarStage.ts の applyCamera。
 *
 * カメラは 2 段で決める:
 *   1. 構図(プリセット): 全身 / バストアップ / 顔。モデルの骨の高さから「どこを中心に・どれだけ離れて映すか」を出す。
 *      骨から計算するので、モデルを替えても同じ見え方になる
 *   2. 見る向き(CameraView): プリセットからの「左右に回す・上下に回す・寄る」。ホイールと Ctrl+左ドラッグで変える
 *
 * 左ドラッグ(窓を動かす・撫でる)はそのまま使うので、回すのは Ctrl+左ドラッグにした(設計案で悠斗が決定)。
 */

export type CameraPreset = "full" | "bust" | "face";
export const CAMERA_PRESETS: readonly CameraPreset[] = ["full", "bust", "face"];

/** 知らない値(古い設定など)は「全身」にする */
export function toCameraPreset(value: string): CameraPreset {
  return (CAMERA_PRESETS as readonly string[]).includes(value) ? (value as CameraPreset) : "full";
}

/** プリセットからの見る向き。Rust の settings.rs の CameraView と同じ形 */
export type CameraView = {
  /** 左右に回した角度(度)。+ = アバターの左手側(画面の右)へ回り込む */
  yaw: number;
  /** 上下に回した角度(度)。+ = 上から見下ろす */
  pitch: number;
  /** 寄り。1 = プリセットの距離、小さいほど寄る */
  zoom: number;
};

export const DEFAULT_VIEW: CameraView = { yaw: 0, pitch: 0, zoom: 1 };

/** 回せる範囲。後ろ姿や真下からは見せない(MAINTENANCE.md「アバターの舞台」) */
export const VIEW_LIMITS = {
  yaw: 70,
  pitchMin: -10,
  pitchMax: 30,
  zoomMin: 0.6,
  zoomMax: 1.6,
} as const;

/** 範囲に収める。数でない値は正面に戻す */
export function clampView(v: Partial<CameraView>): CameraView {
  const num = (x: unknown, d: number) => (typeof x === "number" && Number.isFinite(x) ? x : d);
  const clamp = (x: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, x));
  return {
    yaw: clamp(num(v.yaw, 0), -VIEW_LIMITS.yaw, VIEW_LIMITS.yaw),
    pitch: clamp(num(v.pitch, 0), VIEW_LIMITS.pitchMin, VIEW_LIMITS.pitchMax),
    zoom: clamp(num(v.zoom, 1), VIEW_LIMITS.zoomMin, VIEW_LIMITS.zoomMax),
  };
}

/** 正面のままか(「正面に戻す」を出すかどうかなど) */
export function isDefaultView(v: CameraView): boolean {
  return Math.abs(v.yaw) < 0.5 && Math.abs(v.pitch) < 0.5 && Math.abs(v.zoom - 1) < 0.01;
}

/** ドラッグ 1 ピクセルで回す角度(度) */
const DEG_PER_PX = 0.35;

/**
 * Ctrl+左ドラッグで回す。右へドラッグするとアバターが右へ回る(カメラは左へ回り込む)ように見せる
 * @param dx 横に動かしたピクセル(右が +) @param dy 縦に動かしたピクセル(下が +)
 */
export function dragView(v: CameraView, dx: number, dy: number): CameraView {
  return clampView({ ...v, yaw: v.yaw - dx * DEG_PER_PX, pitch: v.pitch + dy * DEG_PER_PX });
}

/**
 * ホイールで寄る・引く。奥へ回す(deltaY が -)と寄る。掛け算にして、どの距離でも同じ手応えにする
 * @param deltaY WheelEvent.deltaY(ピクセル単位。1 刻みで 100 ほど)
 */
export function wheelView(v: CameraView, deltaY: number): CameraView {
  return clampView({ ...v, zoom: v.zoom * Math.exp(deltaY * 0.0012) });
}

/** 構図を決めるのに使う骨の高さ(m)。T ポーズ(読み込んだ直後)で測る */
export type BodyHeights = { head: number; neck: number; chest: number; foot: number };

/**
 * プリセットごとの構図。bottom / top は映したい範囲の下端・上端を骨の高さから出す式、
 * room は画面の上に空けておく割合(吹き出しのため)。値は MAINTENANCE.md「アバターの舞台」
 */
const FRAMES: Record<
  CameraPreset,
  { bottom: (b: BodyHeights) => number; top: (b: BodyHeights) => number; room: number }
> = {
  // 全身: 足元(影が入るよう少し下)から頭のてっぺんまで
  full: { bottom: (b) => b.foot - 0.06, top: (b) => b.head + 0.14, room: 0.2 },
  // バストアップ: 胸の少し下から
  bust: { bottom: (b) => b.chest - 0.2, top: (b) => b.head + 0.2, room: 0.26 },
  // 顔: 首の付け根から
  face: { bottom: (b) => b.neck - 0.08, top: (b) => b.head + 0.2, room: 0.26 },
};

/** 画面の下に空けておく割合(足や胸の下端がぴったり切れないように) */
const BOTTOM_ROOM = 0.03;

/**
 * プリセットの構図: カメラが見る点の高さ(targetY)と、そこからの距離(distance)。
 * 縦の視野角 fovDeg のカメラで、映したい範囲が画面の (1 - room - BOTTOM_ROOM) に収まる距離にする
 */
export function framePreset(
  preset: CameraPreset,
  body: BodyHeights,
  fovDeg: number,
): { targetY: number; distance: number } {
  const f = FRAMES[preset];
  const bottom = f.bottom(body);
  const top = Math.max(f.top(body), bottom + 0.2);
  // 画面全体に映る高さ(m)
  const screen = (top - bottom) / (1 - f.room - BOTTOM_ROOM);
  const targetY = bottom - BOTTOM_ROOM * screen + screen / 2;
  const distance = screen / 2 / Math.tan(((fovDeg / 2) * Math.PI) / 180);
  return { targetY, distance };
}

/**
 * 見る向きを当てたカメラの位置。見る点は (0, targetY, 0) のまま、その周りを回る。
 * yaw = 0・pitch = 0 なら真正面(+Z)から水平に見る
 */
export function orbitPosition(
  targetY: number,
  distance: number,
  view: CameraView,
): [number, number, number] {
  const d = distance * view.zoom;
  const yaw = (view.yaw * Math.PI) / 180;
  const pitch = (view.pitch * Math.PI) / 180;
  return [
    d * Math.sin(yaw) * Math.cos(pitch),
    targetY + d * Math.sin(pitch),
    d * Math.cos(yaw) * Math.cos(pitch),
  ];
}
