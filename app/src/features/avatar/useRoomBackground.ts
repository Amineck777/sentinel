/**
 * 部屋モードの背景を舞台へ当てる(ADR 0122 PR3)。
 *
 * 設定(背景のモード・部屋の種類・色・画像ファイル)が変わったら、画像なら Rust に読んでもらい
 * (room.rs。設定済みのファイルだけ読める)、縮めてから舞台へ渡す。
 * 読めなかったときは理由を返し、背景はグラデーションにして描き続ける(窓が真っ黒にならないように)。
 */
import { useEffect, useState } from "react";
import type { AvatarStage } from "./avatarStage";
import {
  toBackgroundMode,
  toRoomColors,
  toRoomKind,
  type BackgroundMode,
} from "./scene/background";
import { decodeRoomImage } from "./scene/stageBackground";
import { readAvatarRoomFile, type ShellSettings } from "../settings/shellSettings";

export function useRoomBackground(
  stage: () => AvatarStage | null,
  shell: ShellSettings,
  options: { inTauri: boolean; ready: boolean },
): { mode: BackgroundMode; error: string | null } {
  const { inTauri, ready } = options;
  const mode = toBackgroundMode(shell.avatarBackgroundMode);
  const kind = toRoomKind(shell.avatarRoomKind);
  const [top, bottom] = toRoomColors(shell.avatarRoomColors);
  const file = shell.avatarRoomFile;
  // 読めなかった理由。どのファイルの話かも持ち、ファイルや種類を替えたら出さない
  // (effect の中で同期に state を消すと描き直しが続くので、出すかどうかは下で決める)
  const [failed, setFailed] = useState<{ file: string; message: string } | null>(null);

  useEffect(() => {
    let cancelled = false;
    const colors: [string, string] = [top, bottom];
    const apply = (image: HTMLCanvasElement | null) =>
      stage()?.setBackground({ mode, kind, colors, image });

    if (mode === "room" && kind === "image") {
      if (!file || !inTauri) {
        // 画像がまだ選ばれていない(ブラウザ開発では読めない)ときはグラデーションで描く
        apply(null);
        return;
      }
      readAvatarRoomFile()
        .then(decodeRoomImage)
        .then((canvas) => {
          if (cancelled) return;
          apply(canvas);
          setFailed(null);
        })
        .catch((e: unknown) => {
          if (cancelled) return;
          apply(null);
          setFailed({ file, message: `背景の画像を読めませんでした: ${String(e)}` });
        });
    } else {
      apply(null);
    }
    return () => {
      cancelled = true;
    };
    // ready: モデルを読み終えたとき(舞台ができた後)にも当て直す
  }, [stage, mode, kind, top, bottom, file, inTauri, ready]);

  const wantsImage = mode === "room" && kind === "image";
  const error = !wantsImage
    ? null
    : !file
      ? "背景の画像がまだ選ばれていません(歯車 → 背景)"
      : failed?.file === file
        ? failed.message
        : null;
  return { mode, error };
}
