/**
 * アバターの足元の「声の輪」(ADR 0128 PR2)。床に寝かせた細い輪と、そのまわりに立つ短い棒で、
 * エヴァの状態を見せる。ホログラムの台座のつもり。
 *
 *   待機中   … 輪がごく薄く出ているだけ
 *   聞いている … 棒がマイクの音量で伸びる
 *   考え中   … 輪の上の 3 本の弧が回る(起動画面と同じ動き)
 *   話している … 棒が口の開き(= 声の大きさ)で伸びる。円形の波形
 *   つながらない … 輪が琥珀色になり、ゆっくり明滅
 *
 * 軽さのために:
 * - 棒 48 本は InstancedMesh 1 つ(描く回数 1 回)。輪と弧も 1 つずつで、合わせて描く回数 +3
 * - 光の計算をしない素の色(MeshBasicMaterial)、影も落とさない
 * - アバターと同じフレームで動かすので、FPS の上限(既定 45)を超えない
 * - 不透明度は HIT_ALPHA より下に抑える。クリック透過は画素の不透明度で「体の上か」を決めるので、
 *   輪や棒の上をクリックしても下のアプリへ通るようにするため
 */
import * as THREE from "three";
import type { AvatarState } from "../cueChannel";
import { HIT_ALPHA } from "./renderBudget";

/** 棒の本数・輪の半径(m)・棒の最長(m) */
export const RING_BARS = 48;
export const RING_RADIUS = 0.42;
export const BAR_MAX_H = 0.09;
const BAR_MIN_H = 0.006;
const BAR_W = 0.011;

/**
 * 不透明度の上限。クリックの当たり(HIT_ALPHA / 255 ≒ 0.47)より少し下にする。
 * 体と重なった所は体の不透明度で当たるので、体のクリックは変わらない
 */
export const RING_MAX_OPACITY = Math.min(0.42, HIT_ALPHA / 255 - 0.04);

/** 動きの量(歯車の「HUD の動き」)。"off" は棒も弧も動かさず、色だけ変える */
export type RingMotion = "normal" | "low" | "off";

/** この状態で、棒を声の大きさで伸ばすか */
export function ringWaves(state: AvatarState): boolean {
  return state === "speaking" || state === "listening";
}

/** 口の開き(母音ごとの重み)を、棒の伸びに使う 0〜1 の大きさにする */
export function levelFromMouth(w: Record<string, number>): number {
  let sum = 0;
  for (const v of Object.values(w)) sum += v;
  // 口パクの重みは 0〜1 が 1 つか 2 つ立つ形。1.3 倍して 1 で頭打ちにすると、話し声でよく伸びる
  return Math.min(1, sum * 1.3);
}

/** i 本目の棒の高さ(m)。level 0 なら最短。棒ごとに少しずらした波を掛けてうねらせる */
export function barHeight(i: number, t: number, level: number): number {
  const wave = 0.5 + 0.5 * Math.abs(Math.sin(t * 6 + i * 0.55));
  const lv = Math.min(1, Math.max(0, level));
  return BAR_MIN_H + (BAR_MAX_H - BAR_MIN_H) * lv * wave;
}

/** 状態ごとの輪の濃さ(RING_MAX_OPACITY に掛ける割合) */
export function ringStrength(state: AvatarState): number {
  if (state === "speaking" || state === "listening" || state === "thinking") return 1;
  if (state === "error") return 0.9;
  if (state === "sleeping" || state === "drowsy") return 0.25;
  return 0.45; // 待機中は控えめに
}

export class VoiceRing {
  private readonly group = new THREE.Group();
  private readonly ring: THREE.Mesh<THREE.RingGeometry, THREE.MeshBasicMaterial>;
  private readonly arcs: THREE.Mesh<THREE.BufferGeometry, THREE.MeshBasicMaterial>;
  private readonly bars: THREE.InstancedMesh<THREE.BoxGeometry, THREE.MeshBasicMaterial>;
  private readonly tmp = new THREE.Object3D();
  private readonly accent = new THREE.Color("#4cc9c6");
  private readonly warn = new THREE.Color("#e8ae52");
  private smooth = 0;
  private spin = 0;
  /** 最後に棒を書き換えたときの大きさ。静かなままなら書き換えを省く */
  private lastLevel = -1;
  motion: RingMotion = "normal";

  constructor(private readonly scene: THREE.Scene) {
    const mat = () =>
      new THREE.MeshBasicMaterial({
        transparent: true,
        depthWrite: false, // 体より先に描かれても体を隠さない(足元の影と同じ)
        side: THREE.DoubleSide,
        opacity: RING_MAX_OPACITY,
      });

    // 床の細い輪(寝かせる)
    this.ring = new THREE.Mesh(new THREE.RingGeometry(RING_RADIUS - 0.004, RING_RADIUS, 96), mat());
    this.ring.rotation.x = -Math.PI / 2;

    // 内側の 3 本の弧。1 つの形にまとめて描く回数を 1 回にする
    const parts = [0, 120, 240].map(
      (deg) =>
        new THREE.RingGeometry(
          RING_RADIUS - 0.05,
          RING_RADIUS - 0.038,
          24,
          1,
          THREE.MathUtils.degToRad(deg),
          THREE.MathUtils.degToRad(50),
        ),
    );
    this.arcs = new THREE.Mesh(mergeRings(parts), mat());
    this.arcs.rotation.x = -Math.PI / 2;
    for (const p of parts) p.dispose();

    // 輪のまわりに立つ棒。高さ 1 の箱を、本ごとに縦に伸ばして使う
    const box = new THREE.BoxGeometry(BAR_W, 1, BAR_W);
    box.translate(0, 0.5, 0); // 根元を床に付ける
    this.bars = new THREE.InstancedMesh(box, mat(), RING_BARS);
    this.bars.frustumCulled = false;
    this.writeBars(0, 0);

    this.group.add(this.ring, this.arcs, this.bars);
    this.group.position.y = 0.003; // 足元の影(0.002)より少し上
    this.group.renderOrder = -1;
    scene.add(this.group);
    this.setColor("#4cc9c6");
  }

  set visible(on: boolean) {
    this.group.visible = on;
  }
  get visible(): boolean {
    return this.group.visible;
  }

  /** 輪の色(テーマの --accent)。つながらないときの琥珀は --warn */
  setColor(accent: string, warn?: string): void {
    this.accent.set(accent);
    if (warn) this.warn.set(warn);
  }

  /** 体の真下へ置く(足元の影と同じ位置。重心移動で腰が少し動く) */
  place(x: number, z: number): void {
    this.group.position.x = x;
    this.group.position.z = z;
  }

  /**
   * 1 フレームぶん動かす。t は秒、dt はこのフレームの秒、level は声の大きさ 0〜1
   * (話している間は口の開き、聞いている間はマイクの音量)
   */
  update(state: AvatarState, t: number, dt: number, level: number): void {
    if (!this.group.visible) return;
    const color = state === "error" ? this.warn : this.accent;
    let strength = ringStrength(state);
    if (state === "error" && this.motion !== "off") strength *= 0.6 + 0.4 * Math.sin(t * 2.5);
    const opacity = RING_MAX_OPACITY * strength;
    for (const m of [this.ring.material, this.bars.material]) {
      m.color.copy(color);
      m.opacity = opacity;
    }
    // 弧は考え中だけ出して回す(「少なめ」「止める」では回さない)
    this.arcs.visible = state === "thinking";
    this.arcs.material.color.copy(color);
    this.arcs.material.opacity = opacity;
    if (this.arcs.visible && this.motion === "normal") {
      this.spin += dt * 2.4;
      this.arcs.rotation.z = this.spin;
    }

    const target = ringWaves(state) && this.motion !== "off" ? level : 0;
    // 上がるときは速く、下がるときはゆっくり(声の切れ目で棒がパタパタしないように)
    this.smooth += (target - this.smooth) * (target > this.smooth ? 0.5 : 0.15);
    if (this.smooth < 0.003) this.smooth = 0;
    // 静かなまま(0 のまま)なら、棒の書き換えを省く
    if (this.smooth === 0 && this.lastLevel === 0) return;
    this.writeBars(t, this.smooth);
  }

  dispose(): void {
    this.scene.remove(this.group);
    this.ring.geometry.dispose();
    this.ring.material.dispose();
    this.arcs.geometry.dispose();
    this.arcs.material.dispose();
    this.bars.geometry.dispose();
    this.bars.material.dispose();
  }

  /** 棒 48 本の位置と高さを書く */
  private writeBars(t: number, level: number): void {
    for (let i = 0; i < RING_BARS; i++) {
      const a = (i / RING_BARS) * Math.PI * 2;
      this.tmp.position.set(
        Math.sin(a) * (RING_RADIUS + 0.012),
        0,
        Math.cos(a) * (RING_RADIUS + 0.012),
      );
      this.tmp.rotation.set(0, a, 0);
      this.tmp.scale.set(1, barHeight(i, t, level), 1);
      this.tmp.updateMatrix();
      this.bars.setMatrixAt(i, this.tmp.matrix);
    }
    this.bars.instanceMatrix.needsUpdate = true;
    this.lastLevel = level;
  }
}

/** いくつかの RingGeometry を 1 つの形にまとめる(three の BufferGeometryUtils を使わずに済む小さな版) */
function mergeRings(parts: THREE.RingGeometry[]): THREE.BufferGeometry {
  const positions: number[] = [];
  const indices: number[] = [];
  let offset = 0;
  for (const g of parts) {
    const pos = g.getAttribute("position");
    for (let i = 0; i < pos.count; i++) positions.push(pos.getX(i), pos.getY(i), pos.getZ(i));
    const index = g.getIndex();
    if (index) for (let i = 0; i < index.count; i++) indices.push(index.getX(i) + offset);
    offset += pos.count;
  }
  const merged = new THREE.BufferGeometry();
  merged.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  merged.setIndex(indices);
  return merged;
}
