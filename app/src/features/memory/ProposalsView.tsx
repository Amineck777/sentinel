import { useCallback, useEffect, useState } from "react";
import type { CoreInfo } from "../../api/client";
import { errText } from "./MemoryApp";
import {
  CATEGORY_LABEL,
  ENTITY_KIND_LABEL,
  PROPOSAL_STATUS_LABEL,
  RUN_STATUS_LABEL,
  STATUS_LABEL,
  call,
  localTime,
  post,
  type Done,
  type EntityKind,
  type ItemType,
  type OrganizeRun,
  type Proposal,
  type ProposalItem,
} from "./memoryApi";

/**
 * 提案(記憶のグラフ 段階5)。記憶の整理係が見つけた「同じことかも」「食い違っているかも」を、
 * マスターが決める。整理係は自分では記憶を書き換えない(間違ってまとめると正しい記憶が消えるため)。
 *
 * - 承認(上を残す / 下を残す): もう片方は「古い版」になる。変更の記録に残り、取り消せる
 * - 却下(別のもの / 両方正しい): 同じ組はもう提案しない
 * - 保留: あとで決める(未決の一覧に残る)
 */
type Which = "open" | "decided";
type Action = "keep_a" | "keep_b" | "reject" | "hold";
type Decided = { batch_id: string | null; item_id?: string; status: string };

export function ProposalsView(props: {
  core: CoreInfo;
  version: number;
  run: (label: string, action: () => Promise<Done | null>) => Promise<void>;
  onOpen: (id: string, kind: ItemType) => void;
}) {
  const { core, version, run, onOpen } = props;
  const [which, setWhich] = useState<Which>("open");
  const [items, setItems] = useState<Proposal[]>([]);
  const [runs, setRuns] = useState<OrganizeRun[]>([]);
  const [organizing, setOrganizing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let alive = true;
    Promise.all([
      call<{ proposals: Proposal[] }>(core, `/memory/proposals?which=${which}`),
      call<{ running: boolean; runs: OrganizeRun[] }>(core, "/memory/organize"),
    ]).then(
      ([p, o]) => {
        if (!alive) return;
        setItems(p.proposals);
        setRuns(o.runs);
        setOrganizing((cur) => cur || o.running);
        setError(null);
      },
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, which, version, reload]);

  /** 今すぐ整理する。終わるまで待つ(記憶の量によって数分かかる) */
  const organize = useCallback(async () => {
    setOrganizing(true);
    try {
      const r = await call<{ status: string; reason?: string }>(core, "/memory/organize", post());
      if (r.status === "skipped" && r.reason === "busy") {
        setError("エヴァが返答している間は整理できません。終わってからもう一度押してください");
      }
    } catch (e) {
      setError(errText(e));
    } finally {
      setOrganizing(false);
      setReload((n) => n + 1);
    }
  }, [core]);

  const decide = (p: Proposal, action: Action, label: string) =>
    run(label, async () => {
      const r = await call<Decided>(core, `/memory/proposals/${p.id}/decide`, post({ action }));
      return r.batch_id ? { batch_id: r.batch_id, item_id: r.item_id ?? "" } : null;
    });

  const reopen = (p: Proposal) =>
    run("未決に戻しました", async () => {
      await call<Decided>(core, `/memory/proposals/${p.id}/reopen`, post());
      return null;
    });

  const last = runs[0];
  return (
    <section className="mem-page" aria-label="提案">
      <div className="mem-filters">
        <div className="mem-seg" role="group" aria-label="表示">
          <button className={which === "open" ? "on" : ""} onClick={() => setWhich("open")}>
            未決
          </button>
          <button className={which === "decided" ? "on" : ""} onClick={() => setWhich("decided")}>
            決めたもの
          </button>
        </div>
        <span className="spacer" />
        <span className="mem-dim mem-small">
          {last
            ? `前回の整理: ${localTime(last.started_at)}(${RUN_STATUS_LABEL[last.status]}・` +
              `${last.counts.pairs ?? 0}組を確かめ、提案 ${(last.counts.merge ?? 0) + (last.counts.conflict ?? 0)}件)`
            : "まだ整理していません"}
        </span>
        <button className="mem-chip" onClick={() => void organize()} disabled={organizing}>
          {organizing ? "整理中…" : "今すぐ整理する"}
        </button>
      </div>
      <p className="mem-dim mem-small">
        しばらく話しかけられていないとき(既定60分)に、1日1回くらい整理係が記憶を見直します。 AI
        は自分では記憶を書き換えません。ここで決めたものだけが変わり、変更の記録から取り消せます。
      </p>
      {error && <p className="mem-error">{error}</p>}
      {items.length === 0 && !error && (
        <p className="mem-empty">
          {which === "open" ? "未決の提案はありません" : "まだありません"}
        </p>
      )}
      <ul className="mem-proposals">
        {items.map((p) => (
          <ProposalCard
            key={p.id}
            p={p}
            onDecide={(a, label) => void decide(p, a, label)}
            onReopen={() => void reopen(p)}
            onOpen={onOpen}
          />
        ))}
      </ul>
    </section>
  );
}

function ProposalCard(props: {
  p: Proposal;
  onDecide: (action: Action, label: string) => void;
  onReopen: () => void;
  onOpen: (id: string, kind: ItemType) => void;
}) {
  const { p, onDecide, onReopen, onOpen } = props;
  const open = p.status === "pending" || p.status === "held";
  const changed = p.a.status !== "active" || p.b.status !== "active";
  const merge = p.kind === "merge";
  const title = merge
    ? p.item_type === "entity"
      ? "同じ人・ものかもしれません"
      : "同じことを言っているかもしれません"
    : "食い違っているかもしれません";
  return (
    <li className={`mem-proposal${open ? "" : " mem-changes--undone"}`}>
      <div className="mem-changes__head">
        <span className={`mem-badge ${merge ? "" : "mem-origin--inferred"}`}>{title}</span>
        {p.status !== "pending" && (
          <span className="mem-badge mem-badge--dim">{PROPOSAL_STATUS_LABEL[p.status]}</span>
        )}
        <time className="mem-dim mem-small">{localTime(p.decided_at ?? p.created_at)}</time>
      </div>
      {p.reason && <p className="mem-small">AI: {p.reason}</p>}
      <div className="mem-proposal__pair">
        <PairItem label="上" item={p.a} p={p} onOpen={onOpen} />
        <PairItem label="下" item={p.b} p={p} onOpen={onOpen} />
      </div>
      {open && changed && (
        <p className="mem-small mem-dim">
          提案のあとで、どちらかを直した・忘れたため、このままでは決められません。 「
          {merge ? "別のもの" : "両方正しい"}」で閉じてください
        </p>
      )}
      <div className="mem-actions">
        {open ? (
          <>
            <button
              onClick={() =>
                onDecide("keep_a", merge ? "上を残してまとめました" : "上を正しいとしました")
              }
              disabled={changed}
            >
              {merge ? "上を残してまとめる" : "上が正しい"}
            </button>
            <button
              onClick={() =>
                onDecide("keep_b", merge ? "下を残してまとめました" : "下を正しいとしました")
              }
              disabled={changed}
            >
              {merge ? "下を残してまとめる" : "下が正しい"}
            </button>
            <button onClick={() => onDecide("reject", "提案を却下しました")}>
              {merge ? "別のもの" : "両方正しい"}
            </button>
            {p.status !== "held" && (
              <button onClick={() => onDecide("hold", "保留にしました")}>保留</button>
            )}
          </>
        ) : (
          <button className="mem-link" onClick={onReopen}>
            {p.status === "approved" ? "取り消して未決に戻す" : "未決に戻す"}
          </button>
        )}
      </div>
    </li>
  );
}

function PairItem(props: {
  label: string;
  item: ProposalItem;
  p: Proposal;
  onOpen: (id: string, kind: ItemType) => void;
}) {
  const { label, item, p, onOpen } = props;
  const deleted = item.status === "deleted";
  return (
    <div className="mem-proposal__item">
      <span className="mem-dim mem-small">{label}</span>
      <div>
        {deleted ? (
          <span className="mem-dim">(完全に削除した記憶)</span>
        ) : (
          <button className="mem-link" onClick={() => onOpen(item.id, p.item_type)}>
            {item.text}
          </button>
        )}
        <div className="mem-item__meta">
          {item.category && <span>{CATEGORY_LABEL[item.category] ?? item.category}</span>}
          {item.kind && <span>{ENTITY_KIND_LABEL[item.kind as EntityKind] ?? item.kind}</span>}
          {item.aliases && item.aliases.length > 0 && <span>別名: {item.aliases.join("、")}</span>}
          {item.created_at && <span>覚えた日 {localTime(item.created_at)}</span>}
          {item.status !== "active" && !deleted && (
            <span className="mem-badge mem-badge--dim">
              いまは{STATUS_LABEL[item.status] ?? item.status}
            </span>
          )}
          {p.keep_id === item.id && p.status !== "approved" && (
            <span className="mem-badge mem-origin--confirmed">AI のおすすめ: 残す</span>
          )}
        </div>
      </div>
    </div>
  );
}
