import { useEffect, useRef, useState } from "react";
import { api, resolveCore } from "../../api/client";
import { CoreLink, coreStateOf, INITIAL_STATE } from "./coreLink";

/**
 * コア接続の確立(handshake or devフォールバック)と、
 * ステータスレールに出す情報(health / Character一覧)の取得。
 * つながるまでは少しずつやり直し、つながったらキャラ一覧を読む。後からコアが起動しても一覧が出る。
 * health は定期ポーリングし、LLM(Ollama)の後から起動/停止に表示が追従する(実装方針 §3)。
 * 中身は coreLink.ts(React を知らない係)。
 */
export function useCore() {
  const [s, setS] = useState(INITIAL_STATE);
  const linkRef = useRef<CoreLink | null>(null);

  useEffect(() => {
    const link = new CoreLink({ resolve: resolveCore, get: (core, path) => api(core, path) }, setS);
    linkRef.current = link;
    link.start();
    return () => {
      link.stop();
      linkRef.current = null;
    };
  }, []);

  const activateCharacter = async (id: string) => {
    if (!s.core) return;
    await api(s.core, `/characters/${id}/activate`, { method: "POST" });
    linkRef.current?.setActive(id);
  };

  return {
    core: s.core,
    coreState: coreStateOf(s),
    ready: s.ready,
    health: s.health,
    characters: s.characters,
    active: s.active,
    activateCharacter,
  } as const;
}
