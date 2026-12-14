import { useEffect } from "react";
import { api, type CoreInfo } from "../../api/client";
import { isTauri } from "../settings/shellSettings";

/**
 * マスターの様子をコアへ届ける(エヴァから話しかける機能。ADR 0124 PR2)。
 *
 * シェル(Rust の get_presence)に「最後の操作から何秒・前の窓が全画面か・アバター窓が見えているか」を
 * 聞き、そのままコアの POST /v1/presence へ送る。コアはこれで「おかえり」「長く作業している」
 * 「全画面だから黙る」を決める。窓の名前や画面の中身は聞かない。
 *
 * ブラウザでの開発(Tauri の外)では様子が分からないので送らない(コアは「分からない」として扱う)。
 */
export const PRESENCE_INTERVAL_MS = 30_000;

export type Presence = { idle_seconds: number; fullscreen: boolean; avatar_visible: boolean };

export async function readPresence(): Promise<Presence> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<Presence>("get_presence");
}

export function usePresence(core: CoreInfo | null): void {
  useEffect(() => {
    if (!core || !isTauri()) return;
    let stopped = false;
    const send = async () => {
      try {
        const p = await readPresence();
        if (stopped) return;
        await api(core, "/presence", { method: "POST", body: JSON.stringify(p) });
      } catch {
        // コアが再起動中など。次の回でまた送る(声かけが少し遅れるだけ)
      }
    };
    void send(); // つながったらすぐ1回(起動直後の「おはよう」を待たせない)
    const id = window.setInterval(() => void send(), PRESENCE_INTERVAL_MS);
    return () => {
      stopped = true;
      window.clearInterval(id);
    };
  }, [core]);
}
