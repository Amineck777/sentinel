/**
 * 背景の値(background.ts)を three.js の背景に当てる(ADR 0122 PR3)。
 *
 *   透明モード: 背景を描かない(scene.background = null)。窓は透明のまま
 *   部屋モード: 単色 = 色、グラデーション = 縦の 2 色を描いた小さな画像、画像 = 窓いっぱいに切り取った画像、
 *               HDRI = 360 度の写真(カメラを回すと背景も回る。色味を環境光にも使う)、
 *               glTF = 3D の部屋(アバターはその中に立つ。部屋の外はグラデーション)
 *
 * 夜は照明に合わせて背景も暗くする(setBrightness)。画像とグラデーションは scene.backgroundIntensity、
 * 単色は色そのものに明るさを掛ける(単色の背景には backgroundIntensity が効かないため)。
 */
import * as THREE from "three";
import { coverUv, fitImageSize, type BackgroundMode, type RoomKind } from "./background";
import { disposeObject, type LoadedHdri } from "./roomLoader";

/** 背景にするもの。image は decodeRoomImage で作ったキャンバス */
export type BackgroundSpec = {
  mode: BackgroundMode;
  kind: RoomKind;
  colors: [string, string];
  image: HTMLCanvasElement | null;
  /** kind が hdri のとき: 読んだ HDRI(roomLoader.ts の loadHdri) */
  hdri?: LoadedHdri | null;
  /** kind が glb のとき: 読んだ部屋(roomLoader.ts の loadRoom) */
  room?: THREE.Group | null;
};

export class StageBackground {
  /** いま背景に使っているテクスチャ(作り直すときに捨てる) */
  private texture: THREE.Texture | null = null;
  /** 単色のときの元の色(明るさを掛ける前) */
  private solid: THREE.Color | null = null;
  private brightness = 1;
  /** 画像の縦横比(窓に合わせて切り取るため)。画像でなければ 0 */
  private imageAspect = 0;
  private viewAspect = 1;
  /** glTF の部屋(シーンに足している間だけ) */
  private room: THREE.Group | null = null;
  /**
   * HDRI から取った環境光の色。舞台が照明を当てるときに、プリセットの空・床の色の代わりに使う。
   * HDRI でなければ null
   */
  ambient: { sky: number; ground: number } | null = null;

  constructor(private readonly scene: THREE.Scene) {}

  /** 背景を替える。前のテクスチャは GPU から捨てる(VRAM に残さない) */
  apply(spec: BackgroundSpec): void {
    this.disposeTexture();
    this.disposeRoom();
    this.solid = null;
    this.imageAspect = 0;
    this.ambient = null;
    this.scene.background = null;
    if (spec.mode === "transparent") {
      // 渡されたのに使わない素材は捨てる(呼ぶ側が読み終えた頃に透明モードへ戻した場合)
      spec.hdri?.texture.dispose();
      if (spec.room) disposeObject(spec.room);
      return;
    }

    if (spec.kind === "hdri" && spec.hdri) {
      this.texture = spec.hdri.texture;
      this.ambient = { sky: spec.hdri.sky, ground: spec.hdri.ground };
    } else if (spec.kind === "glb" && spec.room) {
      this.room = spec.room;
      this.scene.add(spec.room);
      // 部屋の外(窓の外・天井の無い所)はグラデーションにする
      this.texture = gradientTexture(spec.colors[0], spec.colors[1]);
    } else if (spec.kind === "image" && spec.image) {
      const tex = new THREE.CanvasTexture(spec.image);
      tex.colorSpace = THREE.SRGBColorSpace;
      this.imageAspect = spec.image.width / spec.image.height;
      this.texture = tex;
      this.fitImage();
    } else if (spec.kind === "solid") {
      this.solid = new THREE.Color(spec.colors[0]);
    } else {
      // グラデーション(画像が読めなかったときもここへ来て、窓が真っ黒にならないようにする)
      this.texture = gradientTexture(spec.colors[0], spec.colors[1]);
    }
    this.paint();
  }

  /** 照明に合わせた明るさ(0〜1。background.ts の backgroundBrightness) */
  setBrightness(b: number): void {
    if (Math.abs(b - this.brightness) < 0.005) return;
    this.brightness = b;
    this.paint();
  }

  /** 窓の縦横比が変わったら、画像の切り取り方を合わせ直す */
  resize(aspect: number): void {
    this.viewAspect = aspect;
    this.fitImage();
  }

  dispose(): void {
    this.disposeTexture();
    this.disposeRoom();
    this.scene.background = null;
  }

  private disposeRoom(): void {
    if (!this.room) return;
    this.scene.remove(this.room);
    disposeObject(this.room);
    this.room = null;
  }

  private paint(): void {
    if (this.solid) {
      this.scene.background = this.solid.clone().multiplyScalar(this.brightness);
    } else if (this.texture) {
      this.scene.background = this.texture;
      this.scene.backgroundIntensity = this.brightness;
    }
  }

  private fitImage(): void {
    if (!this.texture || this.imageAspect === 0) return;
    const { repeat, offset } = coverUv(this.imageAspect, this.viewAspect);
    this.texture.repeat.set(repeat[0], repeat[1]);
    this.texture.offset.set(offset[0], offset[1]);
  }

  private disposeTexture(): void {
    this.texture?.dispose();
    this.texture = null;
  }
}

/** 上の色から下の色への縦のグラデーションを描いた小さな画像(4×256px) */
function gradientTexture(top: string, bottom: string): THREE.CanvasTexture {
  const canvas = document.createElement("canvas");
  canvas.width = 4;
  canvas.height = 256;
  const ctx = canvas.getContext("2d");
  if (ctx) {
    const g = ctx.createLinearGradient(0, 0, 0, canvas.height);
    g.addColorStop(0, top);
    g.addColorStop(1, bottom);
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

/**
 * 背景の画像ファイルの中身を、描けるキャンバスにする。
 * 長い辺が 2048px を超える画像はここで縮める(MAX_IMAGE_SIDE。大きな写真で VRAM を食わないように)。
 * ImageBitmap をそのままテクスチャにすると上下が逆になるので、キャンバスに描き写してから使う
 */
export async function decodeRoomImage(bytes: ArrayBuffer): Promise<HTMLCanvasElement> {
  const bitmap = await createImageBitmap(new Blob([bytes]));
  try {
    const size = fitImageSize(bitmap.width, bitmap.height) ?? {
      width: bitmap.width,
      height: bitmap.height,
    };
    const canvas = document.createElement("canvas");
    canvas.width = size.width;
    canvas.height = size.height;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("画像を描く場所を作れませんでした");
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(bitmap, 0, 0, size.width, size.height);
    return canvas;
  } finally {
    // 元の大きな画像はすぐ捨てる
    bitmap.close();
  }
}
