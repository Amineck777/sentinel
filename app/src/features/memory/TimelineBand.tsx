import type { Bin } from "./timeline";

/**
 * 期間で絞る帯(段階6)。区切りごとの棒(その時期に始まった記憶の数)と、
 * 「から」「まで」の2本のつまみ。選んだ範囲の棒だけを明るく描く。
 */
export function TimelineBand(props: {
  bins: Bin[];
  range: [number, number]; // 選んでいる区切りの番号(両端を含む)
  shown: number; // その期間に本当だった記憶の数
  onChange: (range: [number, number]) => void;
}) {
  const { bins, range, onChange } = props;
  if (bins.length === 0) {
    return (
      <div className="mem-timeline">
        <span className="mem-dim mem-small">期間のある記憶がまだありません</span>
      </div>
    );
  }
  const max = Math.max(1, ...bins.map((b) => b.count));
  const last = bins.length - 1;
  const [lo, hi] = range;
  const first = bins[lo];
  const end = bins[hi];
  return (
    <div className="mem-timeline" aria-label="期間で絞る">
      <div className="mem-timeline__bars" aria-hidden="true">
        {bins.map((b, i) => (
          <button
            key={b.key}
            tabIndex={-1}
            className={`mem-timeline__bar${i >= lo && i <= hi ? " on" : ""}`}
            style={{ height: `${Math.max(6, (b.count / max) * 100)}%` }}
            title={`${b.label}: ${b.count}件の記憶が始まった`}
            // 棒を押すと、その区切りだけを選ぶ
            onClick={() => onChange([i, i])}
          />
        ))}
      </div>
      <div className="mem-timeline__controls">
        <label>
          から
          <input
            type="range"
            min={0}
            max={last}
            value={lo}
            onChange={(e) => {
              const v = Number(e.target.value);
              onChange([v, Math.max(v, hi)]);
            }}
          />
        </label>
        <label>
          まで
          <input
            type="range"
            min={0}
            max={last}
            value={hi}
            onChange={(e) => {
              const v = Number(e.target.value);
              onChange([Math.min(lo, v), v]);
            }}
          />
        </label>
        <span className="mem-timeline__label">
          {first?.label}
          {hi !== lo && ` 〜 ${end?.label}`}
          <span className="mem-dim"> そのころの記憶 {props.shown}件</span>
        </span>
        {(lo !== 0 || hi !== last) && (
          <button className="mem-link" onClick={() => onChange([0, last])}>
            全期間
          </button>
        )}
      </div>
    </div>
  );
}
