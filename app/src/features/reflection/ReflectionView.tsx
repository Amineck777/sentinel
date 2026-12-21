import { useCallback, useEffect, useState } from "react";
import { errText, type CoreInfo } from "../../api/client";
import { call, localTime, post } from "../memory/memoryApi";
import {
  daysLeft,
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
 * 記憶の窓「振り返り」タブ(夜の振り返り。ADR 0129)。
 *
 * - 最近の振り返り: 夜ごとの手順の結果・ぶれ・エヴァの3行の振り返り
 * - 申し送り: 翌日の返事に入れている注意書き(外せる)。試して使わなかったもの・期限切れも見える
 * - 人格の文の手直しの提案: 決めても人格の文は書き換えない(マスターが自分で直す)
 * - 学習データの候補: 採用したものだけ書き出す。名前は「〇〇」に伏せて書き出す
 */
type Section = "runs" | "notes" | "candidates";

export function ReflectionView(props: { core: CoreInfo }) {
  const { core } = props;
  const [section, setSection] = useState<Section>("runs");
  const [info, setInfo] = useState<ReflectionInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let alive = true;
    call<ReflectionInfo>(core, "/reflection").then(
      (r) => alive && (setInfo(r), setError(null)),
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, reload]);

  const again = useCallback(() => setReload((n) => n + 1), []);
  const pending = info?.status.candidates.pending ?? 0;
  return (
    <section className="mem-page" aria-label="振り返り">
      <div className="mem-filters">
        <div className="mem-seg" role="group" aria-label="表示">
          <button className={section === "runs" ? "on" : ""} onClick={() => setSection("runs")}>
            最近の振り返り
          </button>
          <button className={section === "notes" ? "on" : ""} onClick={() => setSection("notes")}>
            申し送りと提案
          </button>
          <button
            className={section === "candidates" ? "on" : ""}
            onClick={() => setSection("candidates")}
          >
            学習データの候補{pending ? `(${pending})` : ""}
          </button>
        </div>
        <span className="spacer" />
        {info?.status.running && <span className="mem-dim mem-small">いま振り返っています…</span>}
      </div>
      {error && <p className="mem-error">{error}</p>}
      {section === "runs" && info && <RunList runs={info.runs} />}
      {section === "notes" && <NotesPane core={core} onChange={again} />}
      {section === "candidates" && <CandidatesPane core={core} onChange={again} />}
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

function NotesPane(props: { core: CoreInfo; onChange: () => void }) {
  const { core, onChange } = props;
  const [notes, setNotes] = useState<Note[]>([]);
  const [proposals, setProposals] = useState<ReflectionProposal[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let alive = true;
    Promise.all([
      call<{ notes: Note[] }>(core, "/reflection/notes"),
      call<{ proposals: ReflectionProposal[] }>(core, "/reflection/proposals"),
    ]).then(
      ([n, p]) => {
        if (!alive) return;
        setNotes(n.notes);
        setProposals(p.proposals);
      },
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, reload]);

  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      setReload((n) => n + 1);
      onChange();
    } catch (e) {
      setError(errText(e));
    }
  };

  return (
    <>
      <p className="mem-dim mem-small">
        申し送りは、昨夜の振り返りでぶれが見つかったときに、翌日の返事へ入れる短い注意書きです(最大3行・期限3日)。
        前後で小テストを比べ、良くなったものだけ使います。価値観や断り方には触れません。
        同じ申し送りが続くと、人格の文の手直しを提案します(人格の文は自動では書き換えません)。
      </p>
      {error && <p className="mem-error">{error}</p>}
      <h3 className="refl-h">申し送り</h3>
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
                <button
                  onClick={() =>
                    void act(() => call(core, `/reflection/notes/${n.id}`, { method: "DELETE" }))
                  }
                >
                  外す
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>
      <h3 className="refl-h">人格の文の手直しの提案</h3>
      {proposals.length === 0 && <p className="mem-empty">まだありません</p>}
      <ul className="mem-proposals">
        {proposals.map((p) => {
          const open = p.status === "pending" || p.status === "held";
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
    </>
  );
}

function CandidatesPane(props: { core: CoreInfo; onChange: () => void }) {
  const { core, onChange } = props;
  const [which, setWhich] = useState<"pending" | "accepted" | "all">("pending");
  const [items, setItems] = useState<Candidate[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let alive = true;
    call<{ candidates: Candidate[]; counts: Record<string, number> }>(
      core,
      `/reflection/candidates?status=${which}`,
    ).then(
      (r) => {
        if (!alive) return;
        setItems(r.candidates);
        setCounts(r.counts);
      },
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, which, reload]);

  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    setMessage(null);
    try {
      await fn();
      setReload((n) => n + 1);
      onChange();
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
    <>
      <div className="mem-filters">
        <div className="mem-seg" role="group" aria-label="候補の表示">
          <button className={which === "pending" ? "on" : ""} onClick={() => setWhich("pending")}>
            未決 {counts.pending ?? 0}
          </button>
          <button className={which === "accepted" ? "on" : ""} onClick={() => setWhich("accepted")}>
            採用 {counts.accepted ?? 0}
          </button>
          <button className={which === "all" ? "on" : ""} onClick={() => setWhich("all")}>
            すべて
          </button>
        </div>
        <span className="spacer" />
        <button className="mem-chip" onClick={exportAll} disabled={!counts.accepted}>
          採用した候補を書き出す
        </button>
      </div>
      <p className="mem-dim mem-small">
        エヴァのよい返事と、外れた返事の書き直しです。採用したものだけが学習データ(main_persona
        と同じ形の
        JSONL)になります。書き出すとき、記憶にある人の名前は「〇〇」に伏せます。書き出し先は歯車で変えられます。
      </p>
      {error && <p className="mem-error">{error}</p>}
      {message && <p className="mem-small">{message}</p>}
      {items.length === 0 && !error && <p className="mem-empty">候補はありません</p>}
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
    </>
  );
}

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
        {!open && <span className="mem-badge mem-badge--dim">{c.status}</span>}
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
