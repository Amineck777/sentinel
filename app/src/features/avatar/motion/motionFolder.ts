// モーションフォルダからファイルを集める(ADR 0121 の PR5)。
//   - Tauri: 歯車で選んだフォルダを Rust に読んでもらう(src-tauri/src/motions.rs)。
//     任意のファイルを読めないよう、Rust は「設定したフォルダの直下の .vrma / .fbx」だけを返す
//   - ブラウザ開発: app/.env.local の SENTINEL_AVATAR_MOTIONS を、開発サーバーが /__avatar/motions/ で返す
// どのファイルをどの仕草に使うかは clipMap.ts の resolveMotions が決める(歯車の一覧と同じ決め方)。

import { listAvatarMotions, readAvatarMotion } from "../../settings/shellSettings";
import { resolveMotions, type ClipName, type MotionPlan } from "./clipMap";

export type FolderSource = { name: ClipName; file: string; data: ArrayBuffer };

const DEV_URL = "/__avatar/motions/";

/** フォルダの一覧(Tauri なら Rust、ブラウザなら開発サーバー)。フォルダが無ければ null */
async function listFolder(
  inTauri: boolean,
): Promise<{ files: string[]; mapping: string | null } | null> {
  if (inTauri) return listAvatarMotions();
  const r = await fetch(DEV_URL + "index.json");
  return r.ok ? ((await r.json()) as { files: string[]; mapping: string | null }) : null;
}

async function readFile(inTauri: boolean, file: string): Promise<ArrayBuffer> {
  if (inTauri) return readAvatarMotion(file);
  const r = await fetch(DEV_URL + encodeURIComponent(file));
  if (!r.ok) throw new Error(`${file} を読めません(${r.status})`);
  return r.arrayBuffer();
}

/** 使うファイルを読んで返す。読めなかったファイルは problems に足す */
export async function loadMotionFolder(
  inTauri: boolean,
): Promise<{ sources: FolderSource[]; plan: MotionPlan | null }> {
  const folder = await listFolder(inTauri);
  if (!folder) return { sources: [], plan: null };
  const plan = resolveMotions(folder.files, folder.mapping);
  const sources: FolderSource[] = [];
  for (const [name, file] of Object.entries(plan.use) as [ClipName, string][]) {
    try {
      sources.push({ name, file, data: await readFile(inTauri, file) });
    } catch (e) {
      plan.problems.push(String(e));
    }
  }
  return { sources, plan };
}
