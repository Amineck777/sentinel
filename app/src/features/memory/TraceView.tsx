import { useEffect, useState } from "react";
import { errText, type CoreInfo } from "../../api/client";
import type { Highlight } from "./GraphView";
import { KIND_NAME } from "./graphModel";
import {
  EDGE_SHORT,
  SLOT_LABEL,
  STATUS_LABEL,
  call,
  localTime,
  type ItemType,
  type RecallTurn,
  type Trace,
  type TraceItem,
  type TraceSlot,
} from "./memoryApi";

/**
 * 参照履歴(記憶のグラフ 段階4)。エヴァの返答ごとに、何を・なぜ思い出したかを見る。
 *
 * - 左: 最近の返答(マスターの発言と返答の書き出し、思い出した記憶の数)
 * - 右: 使った記憶を枠ごとに(話題から / 関係をたどって / 固定枠)。たどったものは
 *   「どの記憶から、どの関係で」来たかを出す。「グラフで見る」で、記憶タブのグラフに
 *   使った記憶と道すじだけを光らせる(ここにグラフを埋め込むと3列になって狭いため)
 *
 * 思い出しの調整(MAINTENANCE.md の recall_*)の前後で、関係ない記憶が混ざっていないかを見る道具
 */
export function TraceView(props: {
  core: CoreInfo;
  version: number;
  onOpen: (id: string, kind: ItemType) => void;
  onShowGraph: (highlight: Highlight) => void;
}) {
  const { core, version, onOpen, onShowGraph } = props;
  const [turns, setTurns] = useState<RecallTurn[]>([]);
  const [turnId, setTurnId] = useState<string | null>(null);
  const [trace, setTrace] = useState<Trace | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let alive = true;
    call<{ turns: RecallTurn[] }>(core, "/memory/turns?limit=100").then(
      (r) => {
        if (!alive) return;
        setTurns(r.turns);
        setError(null);
        // 何も選んでいなければ、いちばん新しい返答を選ぶ
        setTurnId((cur) => cur ?? r.turns[0]?.id ?? null);
      },
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, version, reload]);

  useEffect(() => {
    if (!turnId) return;
    let alive = true;
    call<Trace>(core, `/memory/turns/${turnId}`).then(
      (t) => alive && setTrace(t),
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, turnId, version, reload]);

  return (
    <div className="mem-body">
      <aside className="mem-turns" aria-label="最近の返答">
        <div className="mem-filters">
          <span className="mem-dim mem-small">新しい順</span>
          <span className="spacer" />
          <button className="mem-chip" onClick={() => setReload((n) => n + 1)}>
            更新
          </button>
        </div>
        {error && <p className="mem-error mem-small">{error}</p>}
        {turns.length === 0 && !error && <p className="mem-empty">まだ返答がありません</p>}
        <ul className="mem-items">
          {turns.map((t) => (
            <li key={t.id}>
              <button
                className={`mem-item${t.id === turnId ? " mem-item--on" : ""}`}
                onClick={() => setTurnId(t.id)}
              >
                <span className="mem-item__text">{queryText(t)}</span>
                {t.reply && <span className="mem-turns__reply">{t.reply}</span>}
                <span className="mem-item__meta">
                  <time>{localTime(t.started_at)}</time>
                  <span>記憶 {t.n_items ?? 0}</span>
                  {(t.n_related ?? 0) > 0 && (
                    <span className="mem-badge mem-trail">関係から {t.n_related}</span>
                  )}
                  {(t.n_knowledge ?? 0) > 0 && (
                    <span className="mem-badge">資料 {t.n_knowledge}</span>
                  )}
                  {t.error && <span className="mem-error">エラー</span>}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </aside>

      <aside className="mem-detail mem-trace" aria-label="使った記憶">
        {trace ? (
          <TracePanel trace={trace} onOpen={onOpen} onShowGraph={onShowGraph} />
        ) : (
          <p className="mem-empty">返答を選んでください</p>
        )}
      </aside>
    </div>
  );
}

const SLOT_ORDER: TraceSlot[] = ["knowledge", "search", "related", "fixed", "unknown"];

function TracePanel(props: {
  trace: Trace;
  onOpen: (id: string, kind: ItemType) => void;
  onShowGraph: (highlight: Highlight) => void;
}) {
  const { trace, onOpen, onShowGraph } = props;
  const { turn } = trace;
  const edgeOrigin = new Map(trace.edges.map((e) => [e.id, e.origin]));
  return (
    <>
      <div className="mem-detail__head">
        <h1>{localTime(turn.started_at)} の返答</h1>
        {trace.nodes.length > 0 && (
          <button
            className="mem-chip"
            onClick={() =>
              onShowGraph({
                label: `${localTime(turn.started_at)} の返答で思い出した記憶を光らせています`,
                nodes: new Set(trace.nodes),
                edges: new Set(trace.edges.map((e) => e.id)),
              })
            }
          >
            グラフで見る
          </button>
        )}
      </div>
      <p className="mem-small mem-dim">
        {[turn.character_id ?? "汎用", turn.model, turn.total_ms != null && `${turn.total_ms} ms`]
          .filter(Boolean)
          .join(" ・ ")}
      </p>
      <h2>マスター</h2>
      <p className="mem-trace__said">{queryText(turn)}</p>
      <h2>返答</h2>
      <p className="mem-trace__said">
        {turn.reply ?? (turn.error ? `エラー: ${turn.error}` : "(なし)")}
      </p>
      {!turn.traced && trace.items.length > 0 && (
        <p className="mem-small mem-dim">
          参照履歴を記録する前の返答です。入れた記憶だけを表示します(枠と道すじは分かりません)
        </p>
      )}
      {trace.items.length === 0 && (
        <p className="mem-dim">この返答では、記憶を思い出していません</p>
      )}
      {SLOT_ORDER.map((slot) => {
        const items = trace.items.filter((it) => it.slot === slot);
        if (items.length === 0) return null;
        return (
          <section key={slot}>
            <h2>
              {SLOT_LABEL[slot]}({items.length})
            </h2>
            <ul className="mem-trace__items">
              {items.map((it) => (
                <TraceRow
                  key={it.position}
                  item={it}
                  inferred={it.edge_ids.some((e) => edgeOrigin.get(e) === "inferred")}
                  onOpen={onOpen}
                />
              ))}
            </ul>
          </section>
        );
      })}
    </>
  );
}

function TraceRow(props: {
  item: TraceItem;
  inferred: boolean;
  onOpen: (id: string, kind: ItemType) => void;
}) {
  const { item, inferred, onOpen } = props;
  const deleted = item.status === "deleted";
  if (item.slot === "knowledge") {
    // 手元の資料。記憶ではないので詳細は開かない(中身は「知識」タブで見る)
    return (
      <li className="mem-trace__item">
        <div className="mem-trace__pick">
          <span className={deleted ? "mem-dim" : ""}>
            {deleted ? "(今は無い、または書き直された資料)" : item.label}
          </span>
          {item.score != null && (
            <span className="mem-item__meta">近さ {item.score.toFixed(2)}</span>
          )}
        </div>
      </li>
    );
  }
  return (
    <li className="mem-trace__item">
      <button
        className="mem-trace__pick"
        title="この記憶の詳細を開く"
        onClick={() => onOpen(item.item_id, item.item_type)}
        disabled={deleted}
      >
        <span className={deleted ? "mem-dim" : ""}>
          {deleted ? "(完全に削除した記憶)" : item.label}
        </span>
        <span className="mem-item__meta">
          {item.kind && <span className="mem-badge">{KIND_NAME[item.kind] ?? item.kind}</span>}
          {item.status !== "active" && !deleted && (
            <span className="mem-badge mem-badge--dim">
              いまは{STATUS_LABEL[item.status] ?? item.status}
            </span>
          )}
          {item.score != null && <span>点 {item.score.toFixed(2)}</span>}
        </span>
        {item.slot === "related" && (
          <span className="mem-trace__path">
            ← {item.seed_label ?? "(削除した記憶)"} から
            {item.via_id
              ? `、同じ「${item.via_label ?? "?"}」に触れている`
              : `「${EDGE_SHORT[item.edge_type ?? ""] ?? item.edge_type}」の関係`}
            {inferred && <span className="mem-origin--inferred">(AI の推測)</span>}
          </span>
        )}
      </button>
    </li>
  );
}

/** マスターの発言の欄。挨拶のとき・原文を消したとき・記録より前の返答は、そう書く */
function queryText(t: RecallTurn): string {
  if (t.query) return t.query;
  if (t.query_message_id) return "(会話の原文を削除しました)";
  return t.traced ? "(挨拶。話題で探していません)" : "(発言の記録なし)";
}
