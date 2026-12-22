import { useEffect, useState } from "react";
import { errText, type CoreInfo } from "../../api/client";
import { call, localTime, post } from "../memory/memoryApi";
import {
  daysLeft,
  isOpenProposal,
  kindText,
  runStatusText,
  runSummary,
  stepResultText,
  triggerText,
  withEditedReply,
  type Candidate,
  type Note,
  type ReflectionInfo,
  type ReflectionProposal,
  type Run,
} from "./reflection";

/**
 * 夜の振り返り(ADR 0129)の画面の部品。記憶の窓の2つのタブに分けて出す。
 *
 * 「〇〇の様子」タブ(見るもの):
 * - ReflectionRuns: 夜ごとの手順の結果・ぶれ・エヴァの3行の振り返り
 * - ReflectionNotes: 申し送り。翌日の返事に入れている注意書き(外せる)
 * 「確認待ち」タブ(マスターが決めるもの):
 * - PersonaProposals: 人格の文の手直し。決めても人格の文は書き換えない(マスターが自分で直す)
 * - LoraCandidates: 学習データの候補。採用したものだけ書き出す(名前は「〇〇」に伏せる)
 */
export function ReflectionRuns(props: { core: CoreInfo; version: number }) {
  const { core, version } = props;
  const [info, setInfo] = useState<ReflectionInfo | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    call<ReflectionInfo>(core, "/reflection").then(
      (r) => alive && (setInfo(r), setError(null)),
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, version]);

  return (
    <section className="mem-page" aria-label="夜の振り返り">
      {info?.status.running && <p className="mem-dim mem-small">いま振り返っています…</p>}
      {error && <p className="mem-error">{error}</p>}
      {info && <RunList runs={info.runs} />}
    </section>
  );
}

function RunList(props: { runs: Run[] }) {
  if (props.runs.length === 0) {
    return (
      <p className="mem-empty">
        まだ振り返っていません。夜(就寝時刻のあと30分さわらないとき)か、歯車の「今すぐ振り返る」で始まります
      </p>
    );
  }
  return (
    <ul className="mem-proposals">
      {props.runs.map((r) => (
        <RunCard key={r.id} run={r} />
      ))}
    </ul>
  );
}

function RunCard(props: { run: Run }) {
  const { run } = props;
  const m = run.stats.measure;
  const drift = m?.drift ?? [];
  return (
    <li className="mem-proposal">
      <div className="mem-changes__head">
        <span className="mem-badge">{run.day} の振り返り</span>
        <span className="mem-badge mem-badge--dim">
          {triggerText(run.trigger)}・{runStatusText(run.status)}
        </span>
        <time className="mem-dim mem-small">{localTime(run.finished_at ?? run.started_at)}</time>
      </div>
      <p className="mem-small">{runSummary(run)}</p>
      {run.stats.diary && <p className="refl-diary">{run.stats.diary.text}</p>}
      {drift.length > 0 && (
        <ul className="refl-list mem-small">
          {drift.map((d) => (
            <li key={d.kind}>
              ぶれ: {kindText(d.kind)}({d.reason})
            </li>
          ))}
        </ul>
      )}
      {run.stats.fix?.tried && <TriedLine tried={run.stats.fix.tried} />}
      <details className="mem-small">
        <summary>手順の結果</summary>
        <ul className="refl-list">
          {run.steps.map((s) => (
            <li key={s.name}>
              {s.label}: {stepResultText(s.result)}
            </li>
          ))}
          {m?.judge && m.judge.avg !== null && (
            <li>
              審査役の平均 {m.judge.avg} 点({m.judge.checked} 件を採点)
            </li>
          )}
          {(run.stats.notes_run ?? []).map((t) => (
            <li key={t}>{t}</li>
          ))}
        </ul>
        {run.error && <p className="mem-error">{run.error}</p>}
      </details>
    </li>
  );
}

function TriedLine(props: { tried: NonNullable<NonNullable<Run["stats"]["fix"]>["tried"]> }) {
  const t = props.tried;
  const score =
    t.before !== undefined && t.after !== undefined
      ? `小テスト ${Math.round(t.before)}% → ${Math.round(t.after)}%`
      : (t.why ?? "");
  return (
    <p className="mem-small">
      申し送りを試した: 「{t.text ?? kindText(t.kind)}」 → {t.adopted ? "使う" : "使わない"}
      {score && `(${score})`}
    </p>
  );
}

const NOTE_STATUS: Record<string, string> = {
  active: "使っている",
  expired: "期限切れ",
  removed: "外した",
  rejected: "試して使わなかった",
};

const PROPOSAL_STATUS: Record<string, string> = {
  pending: "未決",
  held: "保留",
  accepted: "直すことにした",
  rejected: "却下",
};

/** 申し送り(翌日の返事に入れている短い注意書き) */
export function ReflectionNotes(props: { core: CoreInfo; version: number }) {
  const { core, version } = props;
  const [notes, setNotes] = useState<Note[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let alive = true;
    call<{ notes: Note[] }>(core, "/reflection/notes").then(
      (n) => alive && setNotes(n.notes),
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, version, reload]);

  const remove = async (id: string) => {
    setError(null);
    try {
      await call(core, `/reflection/notes/${id}`, { method: "DELETE" });
      setReload((n) => n + 1);
    } catch (e) {
      setError(errText(e));
    }
  };

  return (
    <section className="mem-page" aria-label="申し送り">
      <p className="mem-dim mem-small">
        申し送りは、昨夜の振り返りでぶれが見つかったときに、翌日の返事へ入れる短い注意書きです(最大3行・期限3日)。
        前後で小テストを比べ、良くなったものだけ使います。価値観や断り方には触れません。
        同じ申し送りが続くと、人格の文の手直しを「確認待ち」に出します。
      </p>
      {error && <p className="mem-error">{error}</p>}
      {notes.length === 0 && <p className="mem-empty">まだありません</p>}
      <ul className="mem-proposals">
        {notes.map((n) => (
          <li
            key={n.id}
            className={`mem-proposal${n.status === "active" ? "" : " mem-changes--undone"}`}
          >
            <div className="mem-changes__head">
              <span className="mem-badge">{kindText(n.kind)}</span>
              <span className="mem-badge mem-badge--dim">{NOTE_STATUS[n.status] ?? n.status}</span>
              <time className="mem-dim mem-small">{localTime(n.created_at)}</time>
            </div>
            <p>{n.text}</p>
            <p className="mem-small mem-dim">
              {n.reason}
              {n.before_score !== null &&
                n.after_score !== null &&
                `・小テスト ${Math.round(n.before_score)}% → ${Math.round(n.after_score)}%`}
              {n.status === "active" && `・あと ${daysLeft(n.expires_at)} 日`}
              {n.renewals > 0 && `・${n.renewals} 回延長`}
            </p>
            {n.status === "active" && (
              <div className="mem-actions">
                <button onClick={() => void remove(n.id)}>外す</button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** 人格の文の手直しの提案(確認待ち) */
export function PersonaProposals(props: {
  core: CoreInfo;
  version: number;
  which: "open" | "decided";
  onChange: () => void;
}) {
  const { core, version, which, onChange } = props;
  const [proposals, setProposals] = useState<ReflectionProposal[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    call<{ proposals: ReflectionProposal[] }>(core, "/reflection/proposals").then(
      (p) => alive && setProposals(p.proposals),
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, version]);

  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      onChange(); // 件数の印と、この一覧を読み直す
    } catch (e) {
      setError(errText(e));
    }
  };

  // コアは決めたものも一緒に返すので、ここで分ける
  const shown = proposals.filter((p) => isOpenProposal(p) === (which === "open"));
  return (
    <section aria-label="人格の手直し">
      <div className="mem-group">
        <h2>人格の手直し({shown.length})</h2>
      </div>
      {error && <p className="mem-error">{error}</p>}
      {shown.length === 0 && !error && (
        <p className="mem-dim mem-small">
          {which === "open" ? "決めることはありません" : "まだありません"}
        </p>
      )}
      <ul className="mem-proposals">
        {shown.map((p) => {
          const open = isOpenProposal(p);
          const decide = (action: string) =>
            void act(() => call(core, `/reflection/proposals/${p.id}`, post({ action })));
          return (
            <li key={p.id} className={`mem-proposal${open ? "" : " mem-changes--undone"}`}>
              <div className="mem-changes__head">
                <span className="mem-badge">{kindText(p.kind)}</span>
                <span className="mem-badge mem-badge--dim">
                  {PROPOSAL_STATUS[p.status] ?? p.status}
                </span>
                <time className="mem-dim mem-small">{localTime(p.created_at)}</time>
              </div>
              <p>{p.text}</p>
              <p className="mem-small mem-dim">
                {p.reason}・根拠 {p.run_ids.length} 晩
              </p>
              {open && (
                <div className="mem-actions">
                  <button
                    title="印を付けるだけです。人格の文(Pack の system.md)はご自分で直してください"
                    onClick={() => decide("accept")}
                  >
                    直すことにする
                  </button>
                  <button onClick={() => decide("reject")}>却下</button>
                  {p.status !== "held" && <button onClick={() => decide("hold")}>保留</button>}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** 学習データの候補(確認待ち)。決めたものの側では、採用したものを書き出せる */
export function LoraCandidates(props: {
  core: CoreInfo;
  version: number;
  which: "open" | "decided";
  onChange: () => void;
}) {
  const { core, version, which, onChange } = props;
  const [items, setItems] = useState<Candidate[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    call<{ candidates: Candidate[]; counts: Record<string, number> }>(
      core,
      `/reflection/candidates?status=${which === "open" ? "pending" : "all"}`,
    ).then(
      (r) => {
        if (!alive) return;
        setItems(
          which === "open" ? r.candidates : r.candidates.filter((c) => c.status !== "pending"),
        );
        setCounts(r.counts);
      },
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, which, version]);

  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    setMessage(null);
    try {
      await fn();
      onChange(); // 件数の印と、この一覧を読み直す
    } catch (e) {
      setError(errText(e));
    }
  };

  const exportAll = () =>
    void act(async () => {
      const r = await call<{ path: string | null; count: number }>(
        core,
        "/reflection/candidates/export",
        post(),
      );
      setMessage(r.path ? `${r.count} 件を書き出しました: ${r.path}` : "書き出す候補がありません");
    });

  return (
    <section aria-label="学習データの候補">
      <div className="mem-group">
        <h2>学習データの候補({items.length})</h2>
        <span className="spacer" />
        {(counts.accepted ?? 0) > 0 && (
          <button
            className="mem-chip"
            title="採用したものを main_persona と同じ形の JSONL に書き出します。記憶にある人の名前は「〇〇」に伏せます。書き出し先は歯車で変えられます"
            onClick={exportAll}
          >
            採用した{counts.accepted}件を書き出す
          </button>
        )}
      </div>
      {error && <p className="mem-error">{error}</p>}
      {message && <p className="mem-small">{message}</p>}
      {items.length === 0 && !error && (
        <p className="mem-dim mem-small">
          {which === "open" ? "決めることはありません" : "まだありません"}
        </p>
      )}
      <ul className="mem-proposals">
        {items.map((c) => (
          <CandidateCard
            key={c.id}
            c={c}
            onDecide={(action, messages) =>
              void act(() =>
                call(core, `/reflection/candidates/${c.id}`, post({ action, messages })),
              )
            }
          />
        ))}
      </ul>
    </section>
  );
}

const CANDIDATE_STATUS: Record<string, string> = {
  accepted: "採用",
  rejected: "却下",
  exported: "書き出し済み",
};

function CandidateCard(props: {
  c: Candidate;
  onDecide: (action: "accept" | "reject", messages?: Candidate["messages"]) => void;
}) {
  const { c, onDecide } = props;
  const last = c.messages[c.messages.length - 1]?.content ?? "";
  const [reply, setReply] = useState(last);
  const [editing, setEditing] = useState(false);
  const open = c.status === "pending";
  return (
    <li className={`mem-proposal${open ? "" : " mem-changes--undone"}`}>
      <div className="mem-changes__head">
        <span className="mem-badge">{c.kind === "good" ? "よい返事" : "書き直し"}</span>
        {c.score !== null && <span className="mem-badge mem-badge--dim">審査 {c.score} 点</span>}
        {!open && (
          <span className="mem-badge mem-badge--dim">{CANDIDATE_STATUS[c.status] ?? c.status}</span>
        )}
        <time className="mem-dim mem-small">{localTime(c.created_at)}</time>
      </div>
      <div className="refl-talk">
        {c.messages.slice(0, -1).map((m, i) => (
          <p key={i} className="mem-small">
            <b>{m.role === "user" ? "マスター" : "エヴァ"}:</b> {m.content}
          </p>
        ))}
        {c.rejected && (
          <p className="mem-small refl-rejected">
            <b>前の返事:</b> {c.rejected}
          </p>
        )}
        {editing ? (
          <textarea
            className="refl-edit"
            aria-label="返事を直す"
            value={reply}
            onChange={(e) => setReply(e.target.value)}
          />
        ) : (
          <p>
            <b>エヴァ:</b> {reply}
          </p>
        )}
      </div>
      {c.reason && <p className="mem-small mem-dim">{c.reason}</p>}
      {c.masked_names.length > 0 && (
        <p className="mem-small mem-dim">書き出すとき伏せる名前: {c.masked_names.join("・")}</p>
      )}
      {open && (
        <div className="mem-actions">
          <button
            className="mem-primary"
            disabled={!reply.trim()}
            onClick={() =>
              onDecide("accept", reply !== last ? withEditedReply(c.messages, reply) : undefined)
            }
          >
            {reply !== last ? "直して採用" : "採用"}
          </button>
          <button onClick={() => setEditing((v) => !v)}>
            {editing ? "直すのをやめる" : "直す"}
          </button>
          <button onClick={() => onDecide("reject")}>却下</button>
        </div>
      )}
    </li>
  );
}
