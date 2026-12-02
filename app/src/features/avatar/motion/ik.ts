// 腕の IK(逆運動学)の計算(ADR 0121。学習ノート 36)。
// 「手首をここに置きたい」から、肩・肘の位置と骨の向きを逆算する。three.js のベクトル計算だけを使い、
// VRM やシーンは知らない純粋な関数にしてある(Vitest で形を確かめられるように)。
//
// 2 段 IK(two-bone IK)の考え方:
//   肩 A・肘 E・手首 T の三角形で、上腕の長さ l1・前腕の長さ l2・肩から手首までの距離 d が分かれば、
//   余弦定理で「肩の角度」が決まる。三角形は肩→手首の線を軸に一回り回せるので、
//   どちらへ肘を出すか(pole = 肘を向けたい方向)を別にもらって 1 つに決める。

import * as THREE from "three";

/** 腕を伸ばし切らない割合。伸ばし切ると肘の向きが定まらず、ガクッと反って見えるため */
export const MAX_REACH = 0.98;

/**
 * 2 段 IK を解く。戻り値は肘の位置と、実際に届く手首の位置(遠すぎる目標は手前で止める)。
 * @param shoulder 上腕の付け根(肩)の位置
 * @param l1 上腕の長さ(肩→肘)
 * @param l2 前腕の長さ(肘→手首)
 * @param target 手首を置きたい位置
 * @param pole 肘を出したい方向(肩から見て。長さは問わない)
 */
export function solveTwoBone(
  shoulder: THREE.Vector3,
  l1: number,
  l2: number,
  target: THREE.Vector3,
  pole: THREE.Vector3,
): { elbow: THREE.Vector3; wrist: THREE.Vector3 } {
  const toTarget = target.clone().sub(shoulder);
  const raw = toTarget.length();
  // 近すぎる(肘を畳み切っても届かないほど手前)・遠すぎる目標は、届く範囲に収める
  const minReach = Math.abs(l1 - l2) + 1e-4;
  const d = THREE.MathUtils.clamp(raw, minReach, (l1 + l2) * MAX_REACH);
  const n = raw > 1e-6 ? toTarget.multiplyScalar(1 / raw) : new THREE.Vector3(0, -1, 0);
  const wrist = shoulder.clone().addScaledVector(n, d);

  // 余弦定理: 肩の角度 a(肩→手首の線と、肩→肘の線のなす角)
  const cosA = THREE.MathUtils.clamp((l1 * l1 + d * d - l2 * l2) / (2 * l1 * d), -1, 1);
  const sinA = Math.sqrt(1 - cosA * cosA);

  // 肘を出す向き m: pole のうち、肩→手首の線に垂直な成分。pole が線と平行なら適当な垂直方向
  const m = pole.clone().addScaledVector(n, -pole.dot(n));
  if (m.lengthSq() < 1e-8) m.copy(anyPerpendicular(n));
  m.normalize();

  const elbow = shoulder
    .clone()
    .addScaledVector(n, l1 * cosA)
    .addScaledVector(m, l1 * sinA);
  return { elbow, wrist };
}

/** v に垂直な単位ベクトルを 1 つ返す(向きは問わない) */
export function anyPerpendicular(v: THREE.Vector3): THREE.Vector3 {
  const axis = Math.abs(v.y) < 0.9 ? new THREE.Vector3(0, 1, 0) : new THREE.Vector3(1, 0, 0);
  return axis.cross(v).normalize();
}

/**
 * 「骨の向き(along)と、骨の面の向き(side。手のひらの向きなど)」の組を、ある組から別の組へ
 * 回す回転を作る。骨は向きだけ決めても骨の軸まわり(ひねり)が決まらないので、面の向きも渡して 1 つに決める。
 * side は along に垂直でなくてよい(垂直な成分だけを使う)
 */
export function rotationBetweenFrames(
  fromAlong: THREE.Vector3,
  fromSide: THREE.Vector3,
  toAlong: THREE.Vector3,
  toSide: THREE.Vector3,
): THREE.Quaternion {
  const from = frameMatrix(fromAlong, fromSide);
  const to = frameMatrix(toAlong, toSide);
  // to = R * from なので R = to * from^-1(直交行列なので逆行列は転置)
  const r = to.multiply(from.transpose());
  return new THREE.Quaternion().setFromRotationMatrix(r);
}

/** along と side から直交する 3 本の軸(along・side・その外積)を並べた回転行列 */
function frameMatrix(along: THREE.Vector3, side: THREE.Vector3): THREE.Matrix4 {
  const a = along.clone().normalize();
  const s = side.clone().addScaledVector(a, -side.dot(a));
  if (s.lengthSq() < 1e-8) s.copy(anyPerpendicular(a));
  s.normalize();
  const c = new THREE.Vector3().crossVectors(a, s);
  return new THREE.Matrix4().makeBasis(a, s, c);
}
