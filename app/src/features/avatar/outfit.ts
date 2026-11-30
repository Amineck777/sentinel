// 衣装の部位(アバターの舞台 avatarStage.ts の部品。設計の健康診断 2026-11-30 の M3。学習ノート 18)。
// モデルのマテリアルを部位の名前ごとに集め、部位ごとに表示/非表示を切り替える。

import type * as THREE from "three";

/**
 * MToon の輪郭線用マテリアルに three-vrm が付ける名前の後ろ。
 * VRM 0.x(と輪郭線のある 1.0)では、元のマテリアルとは別に「元の名前 (Outline)」ができるので、
 * 部位としては元の名前にまとめ、表示/非表示も一緒に切り替える(片方だけ消すと線だけ浮いて見える)
 */
const OUTLINE_SUFFIX = " (Outline)";

/** マテリアル名から部位の名前を決める。名前が無いものは「(名前なし)」にまとめる */
export function partNameOf(material: { name: string }): string {
  const name = material.name.endsWith(OUTLINE_SUFFIX)
    ? material.name.slice(0, -OUTLINE_SUFFIX.length)
    : material.name;
  return name.trim() === "" ? "(名前なし)" : name;
}

/** 部位の名前 → その名前のマテリアル(同じ名前が複数のメッシュ・輪郭線にあるので配列)。モデルに出てくる順 */
export type Parts = Map<string, THREE.Material[]>;

/** 読み込んだモデルのマテリアルを部位の名前ごとに集める */
export function collectParts(root: THREE.Object3D): Parts {
  const parts: Parts = new Map();
  root.traverse((o) => {
    const mesh = o as THREE.Mesh;
    if (!mesh.isMesh) return;
    // 1つのメッシュが複数のマテリアルを持つことがある(輪郭線もここに足されている)
    const materials = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
    for (const m of materials) {
      const name = partNameOf(m);
      const list = parts.get(name);
      if (!list) parts.set(name, [m]);
      else if (!list.includes(m)) list.push(m);
    }
  });
  return parts;
}

/**
 * hidden に入っている部位だけ隠し、それ以外は表示に戻す。
 * マテリアルの visible を切り替えるだけなので、形や重さは変わらず、すぐ戻せる
 * (three.js は visible=false のマテリアルを描画の対象から外す。1つのメッシュが
 *  複数のマテリアルを持っていても、その部分だけが消える)。
 * モデルに無い名前は無視する(別のモデル用の設定が混ざっていても困らない)
 */
export function applyHiddenParts(parts: Parts, hidden: Iterable<string>): void {
  const names = new Set(hidden);
  for (const [name, materials] of parts) {
    const visible = !names.has(name);
    for (const m of materials) m.visible = visible;
  }
}
