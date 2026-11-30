import { useCallback, useEffect, useMemo, useState } from "react";
import type { CoreInfo } from "../../api/client";
import { errText } from "./MemoryApp";
import {
  call,
  localTime,
  post,
  type AffectHistory,
  type AffectSnapshot,
  type FeelingRow,
  type RelationRow,
} from "./memoryApi";

/**
 * 気持ちのタブ(疑似感情 PR6、ADR 0118 §8)。今のキャラ(エヴァ)の内側を「見る」ための画面。
 *
 * ① 体の層: ホルモン7つの24時間の線(点線 = 基準点)と、脳波モードの5つの帯
 * ② 今ある気持ち: 種類・強さ・相手・理由
 * ③ 信頼・親しさの線
 * ④ 変化の履歴: 気持ち1件・関係の変化1件ごとに「この判定は間違い」(取り消し。元に戻せる)
 *
 * 値を直接書き換えるボタンは作らない(気持ちはマスターが作るものではない)。
 * 初期化は設定画面(歯車)から。
 */

// 1分ごとに読み直す(ホルモンは時間で薄れるので、開いたままでも線が進む)
const REFRESH_MS = 60_000;

// 信頼・親しさの2本の線の色(暗い背景で、色覚の違いがあっても見分けられる組。検証済み)
const TRUST_COLOR = "#338ced";
const CLOSENESS_COLOR = "#e76624";

const BAND_LABEL: Record<string, string> = {
  delta: "δ 眠り",
  theta: "θ まどろみ",
  alpha: "α くつろぎ",
  beta: "β 会話・集中",
  gamma: "γ 高揚",
};

export function FeelingsView(props: { core: CoreInfo; version: number }) {
  const [snap, setSnap] = useState<AffectSnapshot | null>(null);
  const [hist, setHist] = useState<AffectHistory | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // 取り消し・元に戻すをしたら増やす(読み直しの合図)
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let alive = true;
    const load = () =>
      Promise.all([
        call<AffectSnapshot>(props.core, "/affect"),
        call<AffectHistory>(props.core, "/affect/history"),
      ]).then(
        ([s, h]) => {
          if (!alive) return;
          setSnap(s);
          setHist(h);
          setError(null);
        },
        (e: unknown) => alive && setError(errText(e)),
      );
    void load();
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [props.core, props.version, tick]);

  /** 判定1件を取り消す / 元に戻す */
  const flip = useCallback(
    async (target: "feeling" | "relation", id: string, undo: boolean) => {
      try {
        await call(props.core, undo ? "/affect/undo" : "/affect/redo", post({ target, id }));
        setNotice(undo ? "判定を取り消しました(元に戻せます)" : "判定を元に戻しました");
        setTick((t) => t + 1);
      } catch (e) {
        setNotice(errText(e));
      }
    },
    [props.core],
  );

  if (error) {
    return (
      <section className="mem-page">
        <p className="mem-error">{error}</p>
        <p className="mem-dim">
          気持ちはキャラを選んでいるときだけあります(汎用モードには無い)。設定でキャラを選んでください。
        </p>
      </section>
    );
  }
  if (!snap || !hist) return <p className="mem-empty">読み込んでいます…</p>;

  return (
    <section className="mem-page aff" aria-label="気持ち">
      <div className="aff-head">
        <span className="mem-dim">{localTime(snap.at)} 時点。1分ごとに読み直します</span>
        <button className="mem-btn" onClick={() => setTick((t) => t + 1)}>
          読み直す
        </button>
        {notice && <span className="aff-notice">{notice}</span>}
      </div>

      <h2>体の層(24時間)</h2>
      <p className="mem-dim">
        線 = 値、点線 = 基準点(落ち着く場所)。線にカーソルを当てると、その時刻の値が出ます。
        {snap.allostasis.cortisol >= 0.005 &&
          ` 最近ストレスが続いたため、コルチゾールの基準点が少し上がっています(+${snap.allostasis.cortisol.toFixed(3)})。`}
      </p>
      <div className="aff-sparks">
        {Object.keys(hist.curves.hormones).map((k) => (
          <Sparkline
            key={k}
            label={hist.curves.labels[k] ?? k}
            values={hist.curves.hormones[k] ?? []}
            times={hist.curves.at}
            setPoint={hist.curves.set_points[k] ?? 0}
            note={k === "sleep_pressure" ? "最後に話した時刻から" : undefined}
          />
        ))}
      </div>

      <h2>脳波モード(今)</h2>
      <Bands bands={snap.mood.waves.bands} dominant={snap.mood.waves.dominant} />

      <h2>今ある気持ち</h2>
      {snap.feelings.length === 0 ? (
        <p className="mem-dim">目立った気持ちはありません(落ち着いています)</p>
      ) : (
        <table className="mem-table">
          <thead>
            <tr>
              <th>気持ち</th>
              <th>強さ</th>
              <th>相手</th>
              <th>理由</th>
            </tr>
          </thead>
          <tbody>
            {snap.feelings.map((f) => (
              <tr key={`${f.kind}:${f.target ?? ""}`}>
                <td>{f.label}</td>
                <td>
                  <Meter value={f.intensity} />
                </td>
                <td>{f.target ?? "—"}</td>
                <td>{f.reasons.join(" / ") || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <details className="aff-memo">
        <summary>内面メモ(返答のたびにプロンプトへ入る文)</summary>
        <pre>{snap.memo}</pre>
      </details>

      <h2>信頼・親しさ</h2>
      <RelationChart hist={hist} />

      <h2>変化の履歴</h2>
      <p className="mem-dim">
        気持ちは48時間分、関係の変化は最近200件。「この判定は間違い」で、その気持ち(と体への効き目)や関係の変化を取り消せます。取り消しても記録は残り、元に戻せます。
      </p>
      <HistoryTable hist={hist} onFlip={flip} />
    </section>
  );
}

/** ホルモン1つの24時間の線。カーソルの位置の時刻と値を見出しに出す */
function Sparkline(props: {
  label: string;
  values: (number | null)[];
  times: string[];
  setPoint: number;
  note?: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 240;
  const H = 56;
  const n = props.values.length;
  const x = (i: number) => (n <= 1 ? 0 : (i / (n - 1)) * W);
  const y = (v: number) => H - 4 - v * (H - 8);
  // 値の無いところ(睡眠圧の古い時刻)で線を切る
  const path = useMemo(() => {
    let d = "";
    let pen = false;
    props.values.forEach((v, i) => {
      if (v === null) {
        pen = false;
        return;
      }
      d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
      pen = true;
    });
    return d;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.values]);
  const idx = hover ?? n - 1;
  const shown = props.values[idx];
  return (
    <figure className="aff-spark">
      <figcaption>
        <span>{props.label}</span>
        <span className="aff-spark__value">
          {shown === null || shown === undefined ? "—" : shown.toFixed(2)}
          <span className="mem-dim">
            {" "}
            {hover === null ? "今" : localTime(props.times[idx]).slice(-5)}
          </span>
        </span>
      </figcaption>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        preserveAspectRatio="none"
        role="img"
        aria-label={`${props.label}の24時間の値`}
        onMouseMove={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          const i = Math.round(((e.clientX - r.left) / r.width) * (n - 1));
          setHover(Math.max(0, Math.min(n - 1, i)));
        }}
        onMouseLeave={() => setHover(null)}
      >
        <line
          className="aff-spark__base"
          x1={0}
          x2={W}
          y1={y(props.setPoint)}
          y2={y(props.setPoint)}
          vectorEffect="non-scaling-stroke"
        />
        <path className="aff-spark__line" d={path} vectorEffect="non-scaling-stroke" />
        {hover !== null && (
          <line
            className="aff-spark__cross"
            x1={x(hover)}
            x2={x(hover)}
            y1={0}
            y2={H}
            vectorEffect="non-scaling-stroke"
          />
        )}
      </svg>
      <div className="aff-spark__axis mem-dim">
        <span>24時間前</span>
        {props.note && <span>{props.note}</span>}
        <span>今</span>
      </div>
    </figure>
  );
}

/** 0〜1 の値を横棒で */
function Meter(props: { value: number }) {
  return (
    <span className="aff-meter" title={props.value.toFixed(3)}>
      <i style={{ width: `${Math.round(props.value * 100)}%` }} />
      <span>{props.value.toFixed(2)}</span>
    </span>
  );
}

/** 脳波モードの5つの帯(割合。合計 1)。一番強い帯に印 */
function Bands(props: { bands: Record<string, number>; dominant: string }) {
  return (
    <div className="aff-bands">
      {Object.entries(BAND_LABEL).map(([k, label]) => (
        <div key={k} className={`aff-band${k === props.dominant ? " aff-band--on" : ""}`}>
          <span>{label}</span>
          <Meter value={props.bands[k] ?? 0} />
          {k === props.dominant && <span className="aff-tag">今いちばん強い</span>}
        </div>
      ))}
    </div>
  );
}

/**
 * 信頼・親しさの線(階段状。変化があった時刻で段がつく)。生きている変化だけで描く。
 * 印にカーソルを当てると、その変化の理由が出る
 */
function RelationChart(props: { hist: AffectHistory }) {
  const { relationship: rel, at } = props.hist;
  const [hover, setHover] = useState<RelationRow | null>(null);
  // 古い順。初期化の印より前は描かない(初期値からやり直したので)
  const events = useMemo(() => {
    const live = rel.events.filter((e) => e.status === "active").reverse();
    const lastReset = live.map((e) => e.source).lastIndexOf("reset");
    return lastReset >= 0 ? live.slice(lastReset) : live;
  }, [rel.events]);
  const W = 640;
  const H = 184;
  const PAD_L = 28;
  const PAD_R = 64; // 線の右端に名前を置く場所
  const now = Date.parse(at);
  const first = events.length ? Date.parse(events[0].at) : now - 86400_000;
  const t0 = Math.min(first, now - 86400_000);
  const x = (t: number) => PAD_L + ((t - t0) / Math.max(1, now - t0)) * (W - PAD_L - PAD_R);
  // 下に「変化の印」の段(H−26)と時刻の段(H−4)を空ける
  const y = (v: number) => 8 + (1 - v) * (H - 48);
  const step = (key: "trust" | "closeness") => {
    let v = rel.init[key];
    let d = `M${x(t0)},${y(v)}`;
    for (const e of events) {
      const ex = x(Date.parse(e.at));
      d += `L${ex},${y(v)}`;
      v = e[key];
      d += `L${ex},${y(v)}`;
    }
    return d + `L${x(now)},${y(v)}`;
  };
  return (
    <div className="aff-rel">
      <div className="aff-legend">
        <span>
          <i style={{ background: TRUST_COLOR }} />
          信頼 {rel.trust.toFixed(2)}
        </span>
        <span>
          <i style={{ background: CLOSENESS_COLOR }} />
          親しさ {rel.closeness.toFixed(2)}
        </span>
        <span className="mem-dim">
          初期値 信頼 {rel.init.trust} / 親しさ {rel.init.closeness}
        </span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="信頼と親しさの移り変わり">
        {[0, 0.5, 1].map((v) => (
          <g key={v}>
            <line className="aff-grid" x1={PAD_L} x2={W - PAD_R} y1={y(v)} y2={y(v)} />
            <text className="aff-axis" x={PAD_L - 6} y={y(v) + 4} textAnchor="end">
              {v}
            </text>
          </g>
        ))}
        <path d={step("trust")} stroke={TRUST_COLOR} className="aff-rel__line" />
        <path d={step("closeness")} stroke={CLOSENESS_COLOR} className="aff-rel__line" />
        <text className="aff-label" x={W - PAD_R + 6} y={y(rel.trust) + 4}>
          信頼
        </text>
        <text
          className="aff-label"
          x={W - PAD_R + 6}
          // 2本が近いときは名前が重ならないよう少しずらす
          y={y(rel.closeness) + (Math.abs(rel.trust - rel.closeness) < 0.08 ? 16 : 4)}
        >
          親しさ
        </text>
        {events.map((e) => (
          <circle
            key={e.id}
            className={`aff-rel__mark${e.milestone ? " aff-rel__mark--milestone" : ""}`}
            cx={x(Date.parse(e.at))}
            cy={H - 26}
            r={e.milestone ? 5 : 4}
            onMouseEnter={() => setHover(e)}
            onMouseLeave={() => setHover(null)}
          />
        ))}
        <text className="aff-axis" x={PAD_L} y={H - 4} textAnchor="start">
          {localTime(new Date(t0).toISOString())}
        </text>
        <text className="aff-axis" x={W - PAD_R} y={H - 4} textAnchor="end">
          今
        </text>
      </svg>
      <p className="aff-rel__hover mem-dim">
        {hover
          ? `${localTime(hover.at)}: ${relationText(hover)}`
          : events.length
            ? "下の印にカーソルを当てると、変化の理由が出ます(大きい白い印 = 関係の節目)"
            : "まだ変化はありません"}
      </p>
    </div>
  );
}

function signed(x: number): string {
  return `${x >= 0 ? "+" : ""}${x.toFixed(3)}`;
}

function relationText(e: RelationRow): string {
  if (e.source === "reset") return "初期状態に戻した";
  const parts = [];
  if (e.d_trust) parts.push(`信頼 ${signed(e.d_trust)}`);
  if (e.d_closeness) parts.push(`親しさ ${signed(e.d_closeness)}`);
  const head = parts.join("・") || "値の変化なし";
  return `${head}${e.reason ? `「${e.reason}」` : ""}${e.milestone ? ` [節目] ${e.milestone}` : ""}`;
}

/** きっかけの名前(rule:home などを、読める言葉に) */
function sourceText(source: string): string {
  if (source === "extract") return "会話の区切りの判定";
  if (source === "manual") return "手で起こした(確認用)";
  if (source === "reset") return "初期化";
  if (source === "rule:first_of_day") return "その日初めての会話";
  if (source.startsWith("rule:")) return `ルール(${source.slice(5)})`;
  if (source.startsWith("tag:")) return `返答のタグ(${source.slice(4)})`;
  return source || "—";
}

type Row =
  | { type: "feeling"; at: string; data: FeelingRow }
  | { type: "relation"; at: string; data: RelationRow };

/** 気持ちと関係の変化を、新しい順に1つの表へ */
function HistoryTable(props: {
  hist: AffectHistory;
  onFlip: (target: "feeling" | "relation", id: string, undo: boolean) => void;
}) {
  const rows = useMemo<Row[]>(() => {
    const all: Row[] = [
      ...props.hist.feelings.map((f) => ({ type: "feeling" as const, at: f.at, data: f })),
      ...props.hist.relationship.events.map((e) => ({
        type: "relation" as const,
        at: e.at,
        data: e,
      })),
    ];
    return all.sort((a, b) => b.at.localeCompare(a.at));
  }, [props.hist]);
  if (rows.length === 0) return <p className="mem-dim">まだ何もありません</p>;
  return (
    <table className="mem-table aff-history">
      <thead>
        <tr>
          <th>日時</th>
          <th>何が</th>
          <th>中身</th>
          <th>きっかけ</th>
          <th />
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => {
          const status = r.data.status;
          const isReset = r.type === "relation" && r.data.source === "reset";
          return (
            <tr key={`${r.type}:${r.data.id}`} className={`aff-row--${status}`}>
              <td>{localTime(r.at)}</td>
              <td>{r.type === "feeling" ? `気持ち: ${r.data.label}` : "関係"}</td>
              <td>
                {r.type === "feeling"
                  ? `強さ ${r.data.intensity.toFixed(2)}${r.data.status === "active" ? `(今 ${r.data.now.toFixed(2)})` : ""}${r.data.target ? ` → ${r.data.target}` : ""}${r.data.reason ? `「${r.data.reason}」` : ""}`
                  : relationText(r.data)}
              </td>
              <td>{sourceText(r.data.source)}</td>
              <td>
                {isReset ? null : status === "active" ? (
                  <button className="mem-btn" onClick={() => props.onFlip(r.type, r.data.id, true)}>
                    この判定は間違い
                  </button>
                ) : status === "undone" ? (
                  <button
                    className="mem-btn"
                    onClick={() => props.onFlip(r.type, r.data.id, false)}
                  >
                    取り消し済み・元に戻す
                  </button>
                ) : (
                  <span className="mem-dim">初期化済み</span>
                )}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
