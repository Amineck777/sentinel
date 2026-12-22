import { useEffect, useState } from "react";
import type { CoreInfo } from "../../api/client";
import { LoraCandidates, PersonaProposals } from "../reflection/ReflectionView";
import type { ReflectionInfo, ReflectionProposal } from "../reflection/reflection";
import { call, type Done, type ItemType, type Proposal } from "./memoryApi";
import { ProposalsView, type Which } from "./ProposalsView";

/**
 * 確認待ち。マスターが決めることを1か所に集める。
 * 以前は、整理係の提案が「提案」、人格の手直しと学習データの候補が「振り返り」の中にあり、
 * どちらに何件たまっているかが開くまで分からなかった。
 */
export function InboxView(props: {
  core: CoreInfo;
  version: number;
  run: (label: string, action: () => Promise<Done | null>) => Promise<void>;
  onOpen: (id: string, kind: ItemType) => void;
  onChange: () => void;
}) {
  const { core, version, run, onOpen, onChange } = props;
  const [which, setWhich] = useState<Which>("open");
  return (
    <section className="mem-page" aria-label="確認待ち">
      <div className="mem-filters">
        <div className="mem-seg" role="group" aria-label="表示">
          <button className={which === "open" ? "on" : ""} onClick={() => setWhich("open")}>
            まだ決めていない
          </button>
          <button className={which === "decided" ? "on" : ""} onClick={() => setWhich("decided")}>
            決めたもの
          </button>
        </div>
      </div>
      <ProposalsView core={core} version={version} which={which} run={run} onOpen={onOpen} />
      <PersonaProposals core={core} version={version} which={which} onChange={onChange} />
      <LoraCandidates core={core} version={version} which={which} onChange={onChange} />
    </section>
  );
}

/**
 * 確認待ちのタブに出す件数。「保留」にしたものは、あとで決めると言われたものなので数えない
 * (数えると、印がいつまでも消えず、新しい提案に気づけなくなる)。
 * 夜の振り返りのあとで窓を見たときにも合うよう、窓が前に出たときに数え直す。
 */
export function useInboxCount(core: CoreInfo | null, version: number): number {
  const [count, setCount] = useState(0);
  const [focus, setFocus] = useState(0);

  useEffect(() => {
    const again = () => setFocus((n) => n + 1);
    window.addEventListener("focus", again);
    return () => window.removeEventListener("focus", again);
  }, []);

  useEffect(() => {
    if (!core) return;
    let alive = true;
    const pending = (list: { status: string }[]) =>
      list.filter((p) => p.status === "pending").length;
    // どれか1つが読めなくても、読めた分は数える(件数は目安なので、失敗は画面に出さない)
    void Promise.allSettled([
      call<{ proposals: Proposal[] }>(core, "/memory/proposals?which=open").then((r) =>
        pending(r.proposals),
      ),
      call<{ proposals: ReflectionProposal[] }>(core, "/reflection/proposals").then((r) =>
        pending(r.proposals),
      ),
      call<ReflectionInfo>(core, "/reflection").then((r) => r.status.candidates.pending ?? 0),
    ]).then((results) => {
      if (!alive) return;
      setCount(results.reduce((sum, r) => sum + (r.status === "fulfilled" ? r.value : 0), 0));
    });
    return () => {
      alive = false;
    };
  }, [core, version, focus]);

  return count;
}
