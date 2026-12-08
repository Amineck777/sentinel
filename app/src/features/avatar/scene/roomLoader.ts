/**
 * 部屋モードの重い素材(HDRI と glTF の部屋)を読む(ADR 0122 PR4)。
 *
 * どちらも VRAM を食うので、読む前・読んだ直後に大きさを確かめる(background.ts の歯止め):
 *   - HDRI: 横 2048px を超えたら縮める。半精度(16bit)の浮動小数にして GPU へ渡す
 *     (32bit の浮動小数は、GPU によっては滑らかに拡大縮小できないため)
 *   - glTF: 三角形 30 万・テクスチャ約 256MB を超えたら読まずに理由を返す
 * 作ったものは StageBackground が持ち、替えるときに disposeObject で GPU から捨てる。
 */
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { HDRLoader } from "three/examples/jsm/loaders/HDRLoader.js";
import {
  downsampleRgba,
  hdriAmbientColors,
  hdriShrinkFactor,
  roomBudgetProblem,
  textureBytes,
} from "./background";

/** 読んだ HDRI。texture は背景に、sky / ground は環境光の色に使う */
export type LoadedHdri = { texture: THREE.DataTexture; sky: number; ground: number };

/** .hdr(Radiance RGBE)の中身を背景のテクスチャにする */
export function loadHdri(bytes: ArrayBuffer): LoadedHdri {
  // いったん 32bit の浮動小数で読み、縮める・色を測る計算を JS でしやすくする
  const parsed = new HDRLoader().setDataType(THREE.FloatType).parse(bytes);
  const { width, height } = parsed;
  if (!width || !height) throw new Error("HDRI の大きさを読めませんでした");
  const src = parsed.data as Float32Array;
  const small = downsampleRgba(src, width, height, hdriShrinkFactor(width));
  const { sky, ground } = hdriAmbientColors(small.data, small.width, small.height);

  // GPU へは半精度で渡す(VRAM も半分で済む)
  const half = new Uint16Array(small.data.length);
  for (let i = 0; i < small.data.length; i++) half[i] = THREE.DataUtils.toHalfFloat(small.data[i]);
  const texture = new THREE.DataTexture(
    half,
    small.width,
    small.height,
    THREE.RGBAFormat,
    THREE.HalfFloatType,
  );
  // 360 度の写真として、カメラの向きに合わせて見える所が変わるように貼る
  texture.mapping = THREE.EquirectangularReflectionMapping;
  texture.colorSpace = THREE.LinearSRGBColorSpace;
  texture.minFilter = THREE.LinearFilter;
  texture.magFilter = THREE.LinearFilter;
  texture.generateMipmaps = false;
  // HDRLoader と同じく上下を合わせる(.hdr は上の行から並んでいる)
  texture.flipY = true;
  texture.needsUpdate = true;
  return { texture, sky, ground };
}

/** アバターを立たせる場所の目印(glTF の中の空のノードの名前)。無ければ部屋の原点に立つ */
export const AVATAR_SPOT = "avatar_spot";

/**
 * .glb の部屋を読む。大きすぎれば理由つきで失敗する(このとき読んだものは捨ててある)。
 * 部屋の中の avatar_spot がアバターの足元(原点)に来て、その向きがアバターの正面になるよう、部屋ごと動かす
 */
export async function loadRoom(bytes: ArrayBuffer): Promise<THREE.Group> {
  const gltf = await new GLTFLoader().parseAsync(bytes, "");
  const room = gltf.scene;

  const { triangles, texBytes } = measure(room);
  const problem = roomBudgetProblem(triangles, texBytes);
  if (problem) {
    disposeObject(room);
    throw new Error(problem);
  }

  // 部屋に入っている明かり(KHR_lights_punctual)は外す。アバターと同じ照明で照らして、時間帯の変化をそろえるため
  const lights: THREE.Object3D[] = [];
  room.traverse((o) => {
    if ((o as THREE.Light).isLight) lights.push(o);
  });
  for (const l of lights) l.removeFromParent();

  // 目印の位置と向き(左右の回転だけ)の逆を部屋に掛けて、目印をアバターの足元へ持ってくる
  const wrapper = new THREE.Group();
  wrapper.name = "room";
  wrapper.add(room);
  room.updateMatrixWorld(true);
  const spot = room.getObjectByName(AVATAR_SPOT);
  if (spot) {
    const pos = spot.getWorldPosition(new THREE.Vector3());
    const rot = new THREE.Euler().setFromQuaternion(
      spot.getWorldQuaternion(new THREE.Quaternion()),
      "YXZ",
    );
    // 部屋を -yaw 回してから、目印が原点に来るようにずらす
    wrapper.rotation.y = -rot.y;
    wrapper.position.copy(pos.applyAxisAngle(new THREE.Vector3(0, 1, 0), -rot.y).negate());
  }
  return wrapper;
}

/** 三角形の数と、テクスチャの VRAM の見積もり */
function measure(root: THREE.Object3D): { triangles: number; texBytes: number } {
  let triangles = 0;
  const textures = new Set<THREE.Texture>();
  root.traverse((o) => {
    const mesh = o as THREE.Mesh;
    if (!mesh.isMesh) return;
    const g = mesh.geometry;
    triangles += (g.index ? g.index.count : (g.attributes.position?.count ?? 0)) / 3;
    const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
    for (const m of mats) {
      for (const v of Object.values(m)) if ((v as THREE.Texture)?.isTexture) textures.add(v);
    }
  });
  let texBytes = 0;
  for (const t of textures) {
    const img = t.image as { width?: number; height?: number } | undefined;
    if (img?.width && img.height) texBytes += textureBytes(img.width, img.height);
  }
  return { triangles: Math.round(triangles), texBytes };
}

/** 部屋の形・材質・テクスチャを GPU から捨てる */
export function disposeObject(root: THREE.Object3D): void {
  root.traverse((o) => {
    const mesh = o as THREE.Mesh;
    if (!mesh.isMesh) return;
    mesh.geometry.dispose();
    const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
    for (const m of mats) {
      for (const v of Object.values(m)) if ((v as THREE.Texture)?.isTexture) v.dispose();
      m.dispose();
    }
  });
}
