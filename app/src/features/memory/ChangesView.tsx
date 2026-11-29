import { useEffect, useState } from "react";
import type { CoreInfo } from "../../api/client";
import { errText } from "./MemoryApp";
import {
  ACTION_LABEL,
  ACTOR_LABEL,
  EDGE_LABEL,
  ORIGIN_LABEL,
  STATUS_LABEL,
  call,
  localTime,
  type Brief,
  type Change,
} from "./memoryApi";

/**
 * 変更の記録。マスターの操作も、AI の自動の変更(記憶づくり・重複のまとめ)も、
 * 1回の操作ごとに並べ、まとめて元に戻せる。
 */
export function ChangesView(props: {
  core: CoreInfo;
  version: number;
  onUndo: (batch: string) => void;
}) {
  const { core, version } = props;
  const [actor, setActor] = useState("");
  const [changes, setChanges] = useState<Change[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    call<{ changes: Change[] }>(core, `/memory/changes?limit=100&actor=${actor}`).then(
      (r) => alive && setChanges(r.changes),
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, actor, version]);

  return (
    <section className="mem-page" aria-label="変更の記録">
      <div className="mem-filters">
        <select value={actor} onChange={(e) => setActor(e.target.value)} aria-label="誰の変更か">
          <option value="">すべて</option>
          <option value="master">マスター</option>
          <option value="extractor">記憶づくり</option>
          <option value="dedup">重複のまとめ</option>
        </select>
        <span className="mem-dim mem-small">
          新しい順。後から同じ記憶を変えた操作があるときは、新しい方から取り消します。
        </span>
      </div>
      {error && <p className="mem-error">{error}</p>}
      {changes.length === 0 && !error && <p className="mem-empty">まだありません</p>}
      <ul className="mem-changes">
        {changes.map((b) => (
          <li key={b.batch_id} className={b.undone_by ? "mem-changes--undone" : ""}>
            <div className="mem-changes__head">
              <span className="mem-badge">{ACTOR_LABEL[b.actor] ?? b.actor}</span>
              <span>{b.reason}</span>
              <time className="mem-dim">{localTime(b.created_at)}</time>
              <span className="spacer" />
              {b.undone_by ? (
                <span className="mem-dim">取り消し済み</span>
              ) : (
                <button className="mem-link" onClick={() => props.onUndo(b.batch_id)}>
                  元に戻す
                </button>
              )}
            </div>
            <ul className="mem-changes__items">
              {b.changes.map((c, i) => (
                <li key={i}>
                  <span className="mem-dim">{ACTION_LABEL[c.action] ?? c.action}:</span>{" "}
                  <ChangeText itemType={c.item_type} before={c.before} after={c.after} />
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** 変更1件の中身。文が変わったら「旧 → 新」、文が同じなら変わった項目だけを出す */
function ChangeText(props: { itemType: string; before: Brief | null; after: Brief | null }) {
  const { itemType, before, after } = props;
  const now = after ?? before;
  if (!now) return null;
  if (itemType === "edge") return <>{EDGE_LABEL[now.text] ?? now.text}</>;
  if (!after) {
    return (
      <>
        {now.text}
        <span className="mem-dim">(なくなった)</span>
      </>
    );
  }
  if (!before) return <>{now.text}</>;
  if (before.text !== after.text) {
    return (
      <>
        <s className="mem-dim">{before.text}</s> → {after.text}
      </>
    );
  }
  const diffs: string[] = [];
  if (before.status !== after.status) {
    diffs.push(
      `${STATUS_LABEL[before.status] ?? before.status} → ${STATUS_LABEL[after.status] ?? after.status}`,
    );
  }
  if (before.pinned !== after.pinned) diffs.push(after.pinned ? "固定した" : "固定を外した");
  if (before.importance !== after.importance) {
    diffs.push(`重要度 ${before.importance} → ${after.importance}`);
  }
  if (before.origin !== after.origin && after.origin) {
    diffs.push(`確かさ: ${ORIGIN_LABEL[after.origin]}`);
  }
  return (
    <>
      {after.text}
      {diffs.length > 0 && <span className="mem-dim">({diffs.join("、")})</span>}
    </>
  );
}
