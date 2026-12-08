/**
 * 部屋モードの背景を舞台へ当てる(ADR 0122 PR3・PR4)。
 *
 * 設定(背景のモード・部屋の種類・色・背景ファイル)が変わったら、ファイルを使う種類(画像・HDRI・glTF)なら
 * Rust に読んでもらい(room.rs。設定済みのファイルだけ読める)、縮める・大きさを確かめてから舞台へ渡す。
 * 読めなかったときは理由を返し、背景はグラデーションにして描き続ける(窓が真っ黒にならないように)。
 */
import { useEffect, useState } from "react";
import type { AvatarStage } from "./avatarStage";
import {
  FILE_KINDS,
  toBackgroundMode,
  toRoomColors,
  toRoomKind,
  type BackgroundMode,
} from "./scene/background";
import { decodeRoomImage, type BackgroundSpec } from "./scene/stageBackground";
import { disposeObject, loadHdri, loadRoom } from "./scene/roomLoader";
import { readAvatarRoomFile, type ShellSettings } from "../settings/shellSettings";

/** 使わなかった素材を GPU から捨てる */
function discard(extra: Partial<BackgroundSpec>): void {
  extra.hdri?.texture.dispose();
  if (extra.room) disposeObject(extra.room);
}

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
    const base: BackgroundSpec = { mode, kind, colors: [top, bottom], image: null };
    const apply = (extra: Partial<BackgroundSpec> = {}) => {
      const st = stage();
      // 舞台がまだ無い(作り直し中)なら、読んだ素材は捨てる
      if (st) st.setBackground({ ...base, ...extra });
      else discard(extra);
    };
    /** ファイルの中身を、種類ごとの形にする */
    const decode = async (bytes: ArrayBuffer): Promise<Partial<BackgroundSpec>> => {
      if (kind === "hdri") return { hdri: loadHdri(bytes) };
      if (kind === "glb") return { room: await loadRoom(bytes) };
      return { image: await decodeRoomImage(bytes) };
    };

    if (mode === "room" && FILE_KINDS.includes(kind)) {
      if (!file || !inTauri) {
        // ファイルがまだ選ばれていない(ブラウザ開発では読めない)ときはグラデーションで描く
        apply();
        return;
      }
      readAvatarRoomFile()
        .then(decode)
        .then((extra) => {
          // 読んでいる間に設定が替わった: 使わない素材は捨てる
          if (cancelled) return discard(extra);
          apply(extra);
          setFailed(null);
        })
        .catch((e: unknown) => {
          if (cancelled) return;
          apply();
          const msg = e instanceof Error ? e.message : String(e);
          setFailed({ file, message: `背景のファイルを読めませんでした: ${msg}` });
        });
    } else {
      apply();
    }
    return () => {
      cancelled = true;
    };
    // ready: モデルを読み終えたとき(舞台ができた後)にも当て直す
  }, [stage, mode, kind, top, bottom, file, inTauri, ready]);

  const wantsFile = mode === "room" && FILE_KINDS.includes(kind);
  const error = !wantsFile
    ? null
    : !file
      ? "背景のファイルがまだ選ばれていません(歯車 → 背景)"
      : failed?.file === file
        ? failed.message
        : null;
  return { mode, error };
}
