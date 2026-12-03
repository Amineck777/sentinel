// 腕と指を VRM の骨に当てる係(ADR 0121。学習ノート 36)。
// armPoses.ts の「手首をどこに置くか」を、ik.ts で肘・手首の位置に解き、骨の回転にして当てる。
//
// VRM 0.x と 1.0 の違いを吸収するため、計算はすべて「世界の座標」で行う:
//   three-vrm の正規化された骨(normalized bone)は、基準姿勢(T ポーズ)で回転が 0 になるが、
//   VRM 0.x は読み込み時に体ごと 180 度回している(rotateVRM0)ので、骨の軸の向きが 1.0 と逆になる。
//   そこで読み込み直後の T ポーズで「骨の世界での向き」を覚えておき、
//   毎フレーム「T ポーズの向き → なってほしい向き」の回転を、覚えた向きに掛けて当てる。
//   こうすると軸の向きの違いを気にせずに済む(これまでの restPose が両方向を試していたのと同じ問題)。
//
// 体の動き(呼吸・揺れ・お辞儀)は、この係より先に当てておく。手の目標は胸の向きに付いていくので、
// 体が傾いても組んだ手が体から離れない。

import * as THREE from "three";
import type { VRM, VRMHumanBoneName } from "@pixiv/three-vrm";
import type { AvatarState } from "../cueChannel";
import { armPoseFor, type HandGoal, type IdlePose, type Vec3 } from "./armPoses";
import { blendShapeInto, cloneShape, FINGERS, HAND_SHAPES, JOINTS, type Finger } from "./hands";
import { rotationBetweenFrames, solveTwoBone } from "./ik";

/** 手の目標へ寄っていく速さ(大きいほど速い。1 秒でおよそ 1 - e^-rate だけ近づく) */
const HAND_RATE = 4;
/** 指の形が移る速さ */
const FINGER_RATE = 6;

type Side = "left" | "right";

/** 片腕ぶんの、T ポーズで覚えた値と今の値 */
type Arm = {
  side: Side;
  upper: THREE.Object3D;
  lower: THREE.Object3D;
  hand: THREE.Object3D;
  /** 上腕・前腕の長さ */
  l1: number;
  l2: number;
  /** T ポーズでの世界の回転 */
  restUpper: THREE.Quaternion;
  restLower: THREE.Quaternion;
  restHand: THREE.Quaternion;
  /** T ポーズでの骨の向き(世界) */
  alongUpper: THREE.Vector3;
  alongLower: THREE.Vector3;
  alongHand: THREE.Vector3;
  /** 指の関節: 骨と、手のひらへ曲げるときの回転軸(骨の親から見た向き) */
  fingers: { finger: Finger; joint: number; node: THREE.Object3D; axis: THREE.Vector3 }[];
  /** 今の手の目標(体の向きで書いた、胸からの位置と向き)。目標へ毎フレーム少しずつ寄せる */
  cur: {
    pos: THREE.Vector3;
    along: THREE.Vector3;
    palm: THREE.Vector3;
    pole: THREE.Vector3;
  } | null;
  curShape: Record<Finger, number[]>;
};

export class ArmRig {
  private readonly arms: Arm[] = [];
  private readonly chest: THREE.Object3D;
  private readonly hips: THREE.Object3D;
  private readonly head: THREE.Object3D;
  private readonly restChest = new THREE.Quaternion();
  /** T ポーズでの体の向き(世界): キャラの左・上・前 */
  private readonly restL: THREE.Vector3;
  private readonly restU = new THREE.Vector3(0, 1, 0);
  private readonly restF: THREE.Vector3;
  /** 肩幅(左右の上腕の付け根の距離)。手の位置の単位 */
  private readonly shoulderWidth: number;

  /**
   * 読み込んだ直後(骨がまだ T ポーズのまま)に作ること。T ポーズの向きと長さをここで覚える
   */
  constructor(private readonly vrm: VRM) {
    const h = vrm.humanoid;
    const bone = (name: VRMHumanBoneName) => h.getNormalizedBoneNode(name);
    const must = (name: VRMHumanBoneName) => {
      const node = bone(name);
      if (!node) throw new Error(`VRM に ${name} の骨がありません`);
      return node;
    };
    vrm.scene.updateMatrixWorld(true);
    this.hips = must("hips");
    // chest は VRM 1.0 では無くてもよい骨なので、無ければ spine で代わりにする
    this.chest = bone("chest") ?? must("spine");
    this.head = must("head");
    this.chest.getWorldQuaternion(this.restChest);

    const pos = (o: THREE.Object3D) => o.getWorldPosition(new THREE.Vector3());
    const leftShoulder = pos(must("leftUpperArm"));
    const rightShoulder = pos(must("rightUpperArm"));
    this.shoulderWidth = leftShoulder.distanceTo(rightShoulder);
    // キャラの左 = 右肩から左肩への向き(上下の成分は捨てる)。前 = 左 × 上
    this.restL = leftShoulder.clone().sub(rightShoulder).setY(0).normalize();
    this.restF = new THREE.Vector3().crossVectors(this.restL, this.restU).normalize();

    for (const side of ["left", "right"] as const) {
      const upper = must(`${side}UpperArm`);
      const lower = must(`${side}LowerArm`);
      const hand = must(`${side}Hand`);
      const pu = pos(upper);
      const pl = pos(lower);
      const ph = pos(hand);
      // 手の向き: 中指の付け根があればそちらへ。無ければ腕の向きのまま
      const middle = bone(`${side}MiddleProximal`);
      const alongHand = middle ? pos(middle).sub(ph).normalize() : ph.clone().sub(pl).normalize();

      // 指を手のひらへ曲げる回転軸(世界) = 指の向き × 手のひらの向き(T ポーズでは真下)。
      // 骨の親から見た向きに直して覚える(T ポーズでは骨自身の向きと同じ)
      const palmDown = this.restU.clone().negate();
      const fingers: Arm["fingers"] = [];
      for (const finger of FINGERS) {
        JOINTS[finger].forEach((jointName, joint) => {
          const node = bone(`${side}${jointName}` as VRMHumanBoneName);
          if (!node) return;
          const next = node.children.find((c) => c.position.lengthSq() > 0);
          const along = next ? pos(next).sub(pos(node)).normalize() : alongHand.clone();
          const axisWorld = new THREE.Vector3().crossVectors(along, palmDown).normalize();
          const q = node.getWorldQuaternion(new THREE.Quaternion()).invert();
          fingers.push({ finger, joint, node, axis: axisWorld.applyQuaternion(q) });
        });
      }

      this.arms.push({
        side,
        upper,
        lower,
        hand,
        l1: pu.distanceTo(pl),
        l2: pl.distanceTo(ph),
        restUpper: upper.getWorldQuaternion(new THREE.Quaternion()),
        restLower: lower.getWorldQuaternion(new THREE.Quaternion()),
        restHand: hand.getWorldQuaternion(new THREE.Quaternion()),
        alongUpper: pl.clone().sub(pu).normalize(),
        alongLower: ph.clone().sub(pl).normalize(),
        alongHand,
        fingers,
        cur: null,
        curShape: cloneShape(HAND_SHAPES.relaxed),
      });
    }
  }

  /**
   * 1 フレームぶん。体(背骨・胸・頭)の回転を当てたあとに呼ぶ。
   * dt = 0 なら目標へ一気に合わせる(読み込み直後)
   */
  update(
    state: AvatarState,
    idle: IdlePose,
    dt: number,
    override: { left?: HandGoal; right?: HandGoal; rate?: number } = {},
  ): void {
    // 体の動きを当てた後の位置で計算するため、骨の世界の行列を作り直す
    this.vrm.humanoid.normalizedHumanBonesRoot.updateWorldMatrix(true, true);

    // 今の体の向き = T ポーズからの胸の回転
    const qBody = this.chest
      .getWorldQuaternion(new THREE.Quaternion())
      .multiply(this.restChest.clone().invert());
    const L = this.restL.clone().applyQuaternion(qBody);
    const U = this.restU.clone().applyQuaternion(qBody);
    const F = this.restF.clone().applyQuaternion(qBody);
    const dir = (v: Vec3) =>
      new THREE.Vector3()
        .addScaledVector(L, v[0])
        .addScaledVector(U, v[1])
        .addScaledVector(F, v[2]);
    /** 世界のベクトルを体の向き(x=左 u=上 f=前)で書き直す */
    const toBody = (w: THREE.Vector3) => new THREE.Vector3(w.dot(L), w.dot(U), w.dot(F));
    const chestPos = this.chest.getWorldPosition(new THREE.Vector3());

    const pose = armPoseFor(state, idle);
    for (const arm of this.arms) {
      // ときどきの仕草(idleLife.ts)などで差し替えられていれば、そちらを目標にする
      const goal: HandGoal =
        (arm.side === "left" ? override.left : override.right) ??
        (arm.side === "left" ? pose.left : pose.right);

      // 目標の手首の位置(世界)→ 胸からの位置を体の向きで書いたもの
      const goalWorld = this.basePosition(goal, arm, U).add(
        dir(goal.at).multiplyScalar(this.shoulderWidth),
      );
      const goalPos = toBody(goalWorld.sub(chestPos));
      const goalAlong = new THREE.Vector3(...goal.along).normalize();
      const goalPalm = new THREE.Vector3(...goal.palm).normalize();
      const goalPole = new THREE.Vector3(...goal.pole).normalize();

      // 今の目標を、新しい目標へ滑らかに寄せる(状態が変わっても手が瞬間移動しない)
      if (!arm.cur || dt <= 0) {
        arm.cur = { pos: goalPos, along: goalAlong, palm: goalPalm, pole: goalPole };
      } else {
        const k = 1 - Math.exp(-(override.rate ?? HAND_RATE) * dt);
        arm.cur.pos.lerp(goalPos, k);
        arm.cur.along.lerp(goalAlong, k).normalize();
        arm.cur.palm.lerp(goalPalm, k).normalize();
        arm.cur.pole.lerp(goalPole, k).normalize();
      }
      const fk = dt <= 0 ? 1 : 1 - Math.exp(-FINGER_RATE * dt);
      blendShapeInto(arm.curShape, HAND_SHAPES[goal.shape], fk);

      const c = arm.cur;
      const target = chestPos.clone().add(dir([c.pos.x, c.pos.y, c.pos.z]));
      this.solveArm(
        arm,
        target,
        dir([c.along.x, c.along.y, c.along.z]),
        dir([c.palm.x, c.palm.y, c.palm.z]),
        dir([c.pole.x, c.pole.y, c.pole.z]),
      );
      this.applyFingers(arm);
    }
  }

  /** 手首の位置の基準点(世界) */
  private basePosition(goal: HandGoal, arm: Arm, up: THREE.Vector3): THREE.Vector3 {
    switch (goal.base) {
      case "hips":
        return this.hips.getWorldPosition(new THREE.Vector3());
      case "chest":
        return this.chest.getWorldPosition(new THREE.Vector3());
      case "head":
        return this.head.getWorldPosition(new THREE.Vector3());
      case "hang":
        // 肩から腕の長さの 95% だけ真下(体の向きの下)
        return arm.upper
          .getWorldPosition(new THREE.Vector3())
          .addScaledVector(up, -(arm.l1 + arm.l2) * 0.95);
    }
  }

  /** 腕 1 本: IK で肘と手首の位置を出し、上腕・前腕・手の回転を当てる */
  private solveArm(
    arm: Arm,
    target: THREE.Vector3,
    along: THREE.Vector3,
    palm: THREE.Vector3,
    pole: THREE.Vector3,
  ): void {
    const shoulder = arm.upper.getWorldPosition(new THREE.Vector3());
    const { elbow, wrist } = solveTwoBone(shoulder, arm.l1, arm.l2, target, pole);
    const upperDir = elbow.clone().sub(shoulder);
    const foreDir = wrist.clone().sub(elbow);

    // 上腕: 肘の曲がる側(T ポーズでは前)が、前腕のある側を向くように
    const bend = foreDir
      .clone()
      .addScaledVector(upperDir.clone().normalize(), -foreDir.dot(upperDir.clone().normalize()));
    if (bend.lengthSq() < 1e-8) bend.copy(pole);
    const qUpper = rotationBetweenFrames(arm.alongUpper, this.restF, upperDir, bend);
    setWorldQuaternion(arm.upper, qUpper.clone().multiply(arm.restUpper));

    // 前腕: 手首のひねりを前腕と半分ずつ分け合う(手首だけを大きくひねると、
    // 前腕の付け根の肌が雑巾のようにねじれて見えるため)。
    // 「上腕から引き継いだ手のひらの向き」と「手の目標の手のひらの向き」の中間を前腕の手のひらの向きにする
    const palmDown = this.restU.clone().negate();
    const inherited = palmDown.clone().applyQuaternion(qUpper);
    const foreN = foreDir.clone().normalize();
    const flat = (v: THREE.Vector3) => v.clone().addScaledVector(foreN, -v.dot(foreN)).normalize();
    const forePalm = flat(inherited).add(flat(palm));
    if (forePalm.lengthSq() < 1e-6) forePalm.copy(flat(palm));
    const qLower = rotationBetweenFrames(arm.alongLower, palmDown, foreDir, forePalm);
    setWorldQuaternion(arm.lower, qLower.multiply(arm.restLower));

    // 手: 指先の向きと手のひらの向きをそのまま当てる
    const qHand = rotationBetweenFrames(arm.alongHand, palmDown, along, palm);
    setWorldQuaternion(arm.hand, qHand.multiply(arm.restHand));
  }

  /** 指: 関節ごとに、覚えた回転軸のまわりに曲げる */
  private applyFingers(arm: Arm): void {
    for (const f of arm.fingers) {
      f.node.quaternion.setFromAxisAngle(f.axis, arm.curShape[f.finger][f.joint]);
    }
  }
}

/** 骨の回転を「世界での回転」で指定する。親の回転を打ち消して骨自身の回転にし、子の行列も作り直す */
function setWorldQuaternion(node: THREE.Object3D, world: THREE.Quaternion): void {
  const parent = node.parent?.getWorldQuaternion(new THREE.Quaternion()) ?? new THREE.Quaternion();
  node.quaternion.copy(parent.invert().multiply(world));
  node.updateWorldMatrix(false, true);
}
