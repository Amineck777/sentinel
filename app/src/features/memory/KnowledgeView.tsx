import { useEffect, useMemo, useState } from "react";
import { errText, type CoreInfo } from "../../api/client";
import {
  knowledgeNotes,
  knowledgeSummary,
  useKnowledge,
  type KnowledgeDoc,
  type KnowledgeDocDetail,
} from "./knowledge";
import { call, localTime } from "./memoryApi";

/**
 * 「知識」タブ: 手元の資料(知識)として読み込んだファイルを見る。
 *
 * - 左: ファイルの一覧(返事に使った回数つき)
 * - 右: どう分けて読んだかと、どの返事に渡したか。資料が見つからない・関係ないものが混ざるときに、
 *   何が読まれているかを確かめる場所
 * フォルダと使い方は歯車で決める(ここは見るだけ)
 */
export function KnowledgeView(props: { core: CoreInfo; version: number }) {
  const { core, version } = props;
  const { status, error, busy, refresh } = useKnowledge();
  const [docs, setDocs] = useState<KnowledgeDoc[]>([]);
  const [picked, setPicked] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [listError, setListError] = useState<string | null>(null);

  // 読み直しが終わるたびに一覧を読み直す(last.at が変わる)
  const readAt = status?.last?.at;
  const running = status?.running;
  useEffect(() => {
    let alive = true;
    call<{ docs: KnowledgeDoc[] }>(core, "/knowledge/docs").then(
      (r) => alive && setDocs(r.docs),
      (e: unknown) => alive && setListError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, version, readAt, running]);

  const shown = useMemo(() => {
    const word = filter.trim().toLowerCase();
    return word ? docs.filter((d) => d.path.toLowerCase().includes(word)) : docs;
  }, [docs, filter]);
  // 読み直しで消えたファイルを選んだままにしない
  const selected = docs.some((d) => d.id === picked) ? picked : null;

  if (!status) return <p className="mem-empty">{error ?? "読み込んでいます…"}</p>;
  if (!status.roots.length && !docs.length) {
    return (
      <div className="mem-empty">
        <p>まだ資料を読み込んでいません</p>
        <p className="mem-small">
          チャットの歯車 →「行動」のタブ →「記憶と知識」で、メモやマニュアルのフォルダを選べます
        </p>
      </div>
    );
  }
  return (
    <div className="mem-body">
      <div className="mem-list">
        <div className="mem-filters">
          <input
            type="search"
            value={filter}
            placeholder="ファイル名で探す"
            aria-label="ファイル名で探す"
            onChange={(e) => setFilter(e.target.value)}
          />
          <span className="mem-count" role="status">
            {knowledgeSummary(status)}
          </span>
          <button
            className="mem-chip"
            disabled={busy || status.running}
            onClick={() => void refresh()}
          >
            今すぐ読み直す
          </button>
        </div>
        {[...knowledgeNotes(status), error, listError].map(
          (n) =>
            n && (
              <p key={n} className="mem-error mem-small mem-notice">
                {n}
              </p>
            ),
        )}
        <ul className="mem-items">
          {shown.map((d) => (
            <li key={d.id}>
              <button
                className={`mem-item${d.id === selected ? " mem-item--on" : ""}`}
                onClick={() => setPicked(d.id === selected ? null : d.id)}
              >
                <span className="mem-item__text">{d.title}</span>
                <span className="mem-item__meta">
                  <span className="mem-path">{d.path}</span>
                  {d.used > 0 && <span className="mem-badge">返事に {d.used}回</span>}
                  {d.error && <span className="mem-error">読めませんでした</span>}
                </span>
              </button>
            </li>
          ))}
        </ul>
        {!shown.length && !status.running && (
          <p className="mem-empty">
            {filter ? "合うファイルがありません" : ".md と .txt のファイルがありません"}
          </p>
        )}
      </div>
      {selected && (
        <DocPanel
          key={selected}
          core={core}
          id={selected}
          readAt={readAt}
          onClose={() => setPicked(null)}
        />
      )}
    </div>
  );
}

/** 右側: ファイル1つの中身(分けた塊ごと)と、使った返事 */
function DocPanel(props: { core: CoreInfo; id: string; readAt?: string; onClose: () => void }) {
  const { core, id, readAt, onClose } = props;
  const [doc, setDoc] = useState<KnowledgeDocDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    call<KnowledgeDocDetail>(core, `/knowledge/docs/${id}`).then(
      (d) => alive && setDoc(d),
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, id, readAt]);

  return (
    <aside className="mem-detail" aria-label="資料の中身">
      <div className="mem-detail__head">
        <h1>{doc?.title ?? "資料"}</h1>
        <button className="mem-chip" onClick={onClose}>
          閉じる
        </button>
      </div>
      {error && <p className="mem-error">{error}</p>}
      {doc && (
        <>
          <p className="mem-small mem-dim mem-path--full">
            {doc.root} の {doc.path}
            <br />
            {localTime(doc.read_at)} に読み込み
          </p>
          {doc.error && <p className="mem-error">{doc.error}</p>}
          {doc.turns.length > 0 && (
            <>
              <h2>渡した返事</h2>
              <ul className="mem-doc__turns">
                {doc.turns.map((t) => (
                  <li key={`${t.id}-${t.heading}`}>
                    <time className="mem-dim">{localTime(t.started_at)}</time>{" "}
                    {t.query ?? "(会話の原文を削除しました)"}
                  </li>
                ))}
              </ul>
            </>
          )}
          {doc.chunks.length > 0 && (
            <h2>
              読み込んだ中身
              {doc.chunks.length > 1 && `(${doc.chunks.length}個に分けて読んでいます)`}
            </h2>
          )}
          {doc.chunks.map((c) => (
            <section key={c.id} className="mem-doc__chunk">
              {c.heading && <h3>{c.heading}</h3>}
              <p>{c.text}</p>
            </section>
          ))}
        </>
      )}
    </aside>
  );
}
