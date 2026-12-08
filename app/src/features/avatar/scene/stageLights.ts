/**
 * 照明の値(lighting.ts)を three.js の光と足元の影に当てる(ADR 0122 PR1)。
 *
 *   主光源 = DirectionalLight(平行光)1 つ
 *   環境光 = HemisphereLight(空の色が上から、床の色が下から当たる)。AmbientLight より立体感が出る
 *   足元の影 = 地面に寝かせた板に、ぼかした丸を描いたもの。本物の影(シャドウマップ)は重いので使わない
 */
import * as THREE from "three";
import { keyDirection, kelvinToRgb, type LightParams } from "./lighting";
import { SHADOW_MAX_OPACITY } from "./renderBudget";

/** 主光源を置く距離。平行光なので向きだけが効き、距離は見た目に関係しない */
const KEY_DISTANCE = 5;

export class StageLights {
  readonly key = new THREE.DirectionalLight(0xffffff, Math.PI);
  readonly hemi = new THREE.HemisphereLight(0xffffff, 0x888888, 1);
  private readonly shadow: THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
  private readonly shadowTexture: THREE.CanvasTexture;

  constructor(private readonly scene: THREE.Scene) {
    // 平行光はライトの位置から target(原点)へ向かう。target も scene に入れておく
    scene.add(this.key, this.key.target, this.hemi);

    this.shadowTexture = makeBlobTexture();
    const material = new THREE.MeshBasicMaterial({
      map: this.shadowTexture,
      transparent: true,
      // 体より先に描かれても体を隠さないよう、深度は書かない
      depthWrite: false,
      // 色は黒。濃さはテクスチャの不透明度で決める
      color: 0x000000,
    });
    this.shadow = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), material);
    // 板を地面に寝かせる(既定では立っている)
    this.shadow.rotation.x = -Math.PI / 2;
    // 床(y = 0)とぴったり重なるとちらつくので、ほんの少し浮かせる
    this.shadow.position.y = 0.002;
    this.shadow.renderOrder = -1;
    scene.add(this.shadow);
  }

  /** 光の値を当てる */
  apply(p: LightParams): void {
    const [x, y, z] = keyDirection(p.keyAzimuth, p.keyElevation);
    this.key.position.set(x * KEY_DISTANCE, y * KEY_DISTANCE, z * KEY_DISTANCE);
    this.key.intensity = p.keyIntensity;
    const [r, g, b] = kelvinToRgb(p.keyKelvin);
    // kelvinToRgb は見た目の色(sRGB)なので、three.js の計算用の色(リニア)に直して入れる
    this.key.color.setRGB(r, g, b, THREE.SRGBColorSpace);
    this.hemi.intensity = p.ambientIntensity;
    this.hemi.color.setHex(p.skyColor, THREE.SRGBColorSpace);
    this.hemi.groundColor.setHex(p.groundColor, THREE.SRGBColorSpace);
  }

  /** 足元の影を出すか */
  set shadowVisible(on: boolean) {
    this.shadow.visible = on;
  }
  get shadowVisible(): boolean {
    return this.shadow.visible;
  }

  /**
   * 影を体の真下へ置く。x・z は腰の位置(重心移動で少し動く)、大きさは身長に合わせる
   * @param hipsX 腰の x(m) @param hipsZ 腰の z(m) @param height 頭の高さ(m)
   */
  placeShadow(hipsX: number, hipsZ: number, height: number): void {
    this.shadow.position.x = hipsX;
    this.shadow.position.z = hipsZ;
    // 頭の高さ 1.4m のとき、直径 0.6m ほど(肩幅より少し広い)
    const size = Math.max(0.3, height * 0.42);
    this.shadow.scale.set(size, size * 0.8, 1);
  }

  dispose(): void {
    this.scene.remove(this.key, this.key.target, this.hemi, this.shadow);
    this.shadow.geometry.dispose();
    this.shadow.material.dispose();
    this.shadowTexture.dispose();
    this.key.dispose();
    this.hemi.dispose();
  }
}

/**
 * 中心が濃く、外へ向かって消える丸を描いた小さな画像(64px)。
 * 中心の不透明度は SHADOW_MAX_OPACITY(クリック透過の当たりより薄い)
 */
function makeBlobTexture(): THREE.CanvasTexture {
  const size = 64;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d");
  if (ctx) {
    const g = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
    g.addColorStop(0, `rgba(255,255,255,${SHADOW_MAX_OPACITY})`);
    g.addColorStop(0.5, `rgba(255,255,255,${SHADOW_MAX_OPACITY * 0.6})`);
    g.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, size, size);
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}
