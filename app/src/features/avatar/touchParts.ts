/**
 * 触れた部位の判定(アバターに触れる機能。設計 v0.1「部位の判定」)。
 *
 * 舞台(avatarStage.ts)がレイキャストで「体に当たった点」を求め、VRM の骨の位置と一緒にここへ渡す。
 * ここでは「当たった点にいちばん近い骨の線分」で部位を決める。骨は VRM の決まった名前(humanoid)なので、
 * モデルを替えても同じ表で動く。
 *
 * three.js は使わない(座標は {x, y, z} の素の値)。単位はメートル、VRM の向きは「+Z がカメラ側(顔の前)」。
 */

/** 触れた部位 */
export type TouchPart =
  | "head"
  | "hair"
  | "face"
  | "shoulder"
  | "arm"
  | "hand"
  | "chest"
  | "belly"
  | "hip"
  | "leg"
  /** 体のどこかだが、部位を決められなかった(光線が当たらず、画素だけ当たったときなど) */
  | "body";

/** 調整パネル・ログ用の日本語の名前 */
export const PART_LABEL: Record<TouchPart, string> = {
  head: "頭",
  hair: "髪",
  face: "顔・頬",
  shoulder: "肩",
  arm: "腕",
  hand: "手",
  chest: "胸",
  belly: "お腹",
  hip: "腰",
  leg: "脚",
  body: "体",
};

/** 撫でを受け付ける部位(ここで押したときだけ、少し動かしても窓の移動にしない) */
export const STROKEABLE: ReadonlySet<TouchPart> = new Set<TouchPart>(["head", "hair"]);

export type Vec3 = { x: number; y: number; z: number };

/** 部位の判定に使う骨(VRM humanoid の名前) */
export const TOUCH_BONES = [
  "hips",
  "spine",
  "chest",
  "upperChest",
  "neck",
  "head",
  "leftShoulder",
  "rightShoulder",
  "leftUpperArm",
  "rightUpperArm",
  "leftLowerArm",
  "rightLowerArm",
  "leftHand",
  "rightHand",
  "leftMiddleProximal",
  "rightMiddleProximal",
  "leftUpperLeg",
  "rightUpperLeg",
  "leftLowerLeg",
  "rightLowerLeg",
  "leftFoot",
  "rightFoot",
] as const;
export type TouchBone = (typeof TOUCH_BONES)[number];
/** 骨の名前 → 世界座標。モデルに無い骨は入っていなくてよい */
export type BoneMap = Partial<Record<TouchBone, Vec3>>;

/**
 * 頭の形の目安(メートル)。頭の骨(head)は首の付け根あたりにあるので、そこからの相対位置で分ける。
 * 値の意味と直し方は MAINTENANCE.md「アバターに触れる」
 */
export const HEAD_SHAPE = {
  /** 頭のてっぺんまでの高さ(頭の骨から上へ)。頭の線分の終わりに使う */
  TOP: 0.2,
  /** 頭の骨からこれより上なら「頭」(撫でる場所) */
  CROWN_Y: 0.1,
  /** 頭の骨からこれより前(+Z)なら「顔・頬」、後ろなら「髪」 */
  FACE_Z: 0.03,
  /** 頭の真ん中からこれより横に離れていれば、高い所でも「髪」(ツインテールの根元など) */
  SIDE_X: 0.12,
} as const;

const sub = (a: Vec3, b: Vec3): Vec3 => ({ x: a.x - b.x, y: a.y - b.y, z: a.z - b.z });
const add = (a: Vec3, b: Vec3): Vec3 => ({ x: a.x + b.x, y: a.y + b.y, z: a.z + b.z });
const scale = (a: Vec3, k: number): Vec3 => ({ x: a.x * k, y: a.y * k, z: a.z * k });
const dot = (a: Vec3, b: Vec3) => a.x * b.x + a.y * b.y + a.z * b.z;

/** 点 p から線分 a–b までの距離。点だけで測ると長い腕・脚で外れやすいので、線分で測る */
export function distanceToSegment(p: Vec3, a: Vec3, b: Vec3): number {
  const ab = sub(b, a);
  const len2 = dot(ab, ab);
  const k = len2 === 0 ? 0 : Math.max(0, Math.min(1, dot(sub(p, a), ab) / len2));
  const q = add(a, scale(ab, k));
  const d = sub(p, q);
  return Math.sqrt(dot(d, d));
}

/** 部位の線分の表。[部位, 始まりの骨, 終わりの骨]。左右は両方入れる */
type Segment = [TouchPart | "headish", Vec3, Vec3];

function segmentsOf(b: BoneMap): Segment[] {
  const out: Segment[] = [];
  const seg = (part: Segment[0], from?: Vec3, to?: Vec3) => {
    if (from && to) out.push([part, from, to]);
  };
  // 頭まわり(首〜頭のてっぺん)は、あとで頭・顔・髪に分けるので「headish」でまとめる
  if (b.head) {
    seg("headish", b.neck ?? b.head, b.head);
    seg("headish", b.head, add(b.head, { x: 0, y: HEAD_SHAPE.TOP, z: 0 }));
  }
  const chestTop = b.upperChest ?? b.chest;
  seg("chest", chestTop, b.neck);
  if (b.upperChest) seg("chest", b.chest, b.upperChest);
  seg("belly", b.spine, b.chest);
  seg("hip", b.hips, b.spine);
  for (const side of ["left", "right"] as const) {
    const upperArm = b[`${side}UpperArm`];
    const lowerArm = b[`${side}LowerArm`];
    const hand = b[`${side}Hand`];
    const upperLeg = b[`${side}UpperLeg`];
    seg("shoulder", b[`${side}Shoulder`] ?? b.neck, upperArm);
    seg("arm", upperArm, lowerArm);
    seg("arm", lowerArm, hand);
    // 手のひら: 中指の付け根まで。指の骨が無いモデルは、前腕の向きに少しだけ伸ばす
    const finger = b[`${side}MiddleProximal`];
    if (hand)
      seg("hand", hand, finger ?? (lowerArm ? add(hand, scale(sub(hand, lowerArm), 0.4)) : hand));
    seg("hip", b.hips, upperLeg);
    seg("leg", upperLeg, b[`${side}LowerLeg`]);
    seg("leg", b[`${side}LowerLeg`], b[`${side}Foot`]);
  }
  return out;
}

/** 頭まわりの点を、頭・顔・髪に分ける */
function headPart(p: Vec3, head: Vec3): TouchPart {
  const rel = sub(p, head);
  if (rel.y >= HEAD_SHAPE.CROWN_Y) {
    return Math.abs(rel.x) > HEAD_SHAPE.SIDE_X ? "hair" : "head";
  }
  return rel.z >= HEAD_SHAPE.FACE_Z ? "face" : "hair";
}

/**
 * 体に当たった点 p の部位を決める。
 * hairMaterial は「当たったマテリアルの名前が髪らしい」とき true(頭から離れた長い髪の毛先を髪にするため)
 */
export function classifyPoint(p: Vec3, bones: BoneMap, hairMaterial = false): TouchPart {
  let best: Segment[0] | null = null;
  let bestDist = Infinity;
  for (const [part, a, b] of segmentsOf(bones)) {
    const d = distanceToSegment(p, a, b);
    if (d < bestDist) {
      bestDist = d;
      best = part;
    }
  }
  if (best === null) return "body";
  if (best === "headish") return headPart(p, bones.head!);
  // 頭から離れた所でも、髪のマテリアルに当たったなら髪(背中まで届く長い髪など)
  return hairMaterial ? "hair" : best;
}

/** マテリアル名が髪らしいか(モデル作者の付け方はばらばらなので、よくある名前だけ見る) */
export function isHairMaterialName(name: string): boolean {
  return /hair|髪|kami/i.test(name);
}
