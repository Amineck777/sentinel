/**
 * 起動画面の回るリング(ADR 0127)。SVG だけで描き、回すのは CSS(splash.css の .splash__spin)。
 * three.js を使わないのは、起動画面そのものを軽く・すぐ出すため。
 *
 * 外から順に: 目盛りの輪(ゆっくり)/ 途切れた太い弧(逆回り)/ 進み具合の輪(回らない)/
 * 点線の輪 / 内側の短い弧(速め、逆回り)/ 中央の暗い円。座標はどれも 400×400 の中心 (200,200)。
 */
import { memo } from "react";

const C = 200;
/** 進み具合の輪の半径と、その円周(stroke-dasharray で伸ばす長さの基準) */
const PROGRESS_R = 140;
const PROGRESS_LEN = 2 * Math.PI * PROGRESS_R;

/** 角度 a0→a1(度。真上が 0、時計回り)の弧の path */
function arc(r: number, a0: number, a1: number): string {
  const p = (a: number) => {
    const rad = ((a - 90) * Math.PI) / 180;
    return [C + r * Math.cos(rad), C + r * Math.sin(rad)];
  };
  const [x0, y0] = p(a0);
  const [x1, y1] = p(a1);
  return `M${x0} ${y0}A${r} ${r} 0 ${a1 - a0 > 180 ? 1 : 0} 1 ${x1} ${y1}`;
}

/** 目盛り: 3 度ごとに 120 本。10 本ごとに長く太く */
const TICKS = Array.from({ length: 120 }, (_, i) => {
  const a = (i * 3 * Math.PI) / 180;
  const long = i % 10 === 0;
  const r0 = long ? 182 : 186;
  const r1 = 192;
  return {
    x1: C + r0 * Math.sin(a),
    y1: C - r0 * Math.cos(a),
    x2: C + r1 * Math.sin(a),
    y2: C - r1 * Math.cos(a),
    long,
  };
});
const SEGMENTS: [number, number][] = [
  [10, 70],
  [80, 95],
  [105, 170],
  [190, 250],
  [262, 275],
  [285, 350],
];
const INNER: [number, number][] = [
  [0, 40],
  [120, 160],
  [240, 280],
];

/** リングの形は変わらないので、進み具合だけを受け取り、ほかは描き直さない(memo) */
const Static = memo(function Static() {
  return (
    <>
      <g className="splash__spin" style={{ animationDuration: "60s" }}>
        {TICKS.map((t, i) => (
          <line
            key={i}
            className="splash__line"
            x1={t.x1}
            y1={t.y1}
            x2={t.x2}
            y2={t.y2}
            strokeWidth={t.long ? 1.6 : 0.8}
            opacity={t.long ? 0.9 : 0.45}
          />
        ))}
        <circle className="splash__line" cx={C} cy={C} r={196} strokeWidth={0.8} opacity={0.35} />
      </g>
      <g className="splash__spin splash__spin--rev" style={{ animationDuration: "22s" }}>
        {SEGMENTS.map(([a, b]) => (
          <path
            key={a}
            className="splash__line"
            d={arc(160, a, b)}
            strokeWidth={9}
            opacity={0.55}
          />
        ))}
      </g>
      <circle className="splash__track" cx={C} cy={C} r={PROGRESS_R} strokeWidth={5} />
    </>
  );
});

export function Rings(props: { progress: number }) {
  const len = PROGRESS_LEN * Math.min(Math.max(props.progress, 0), 1);
  return (
    <svg className="splash__rings" viewBox="0 0 400 400" aria-hidden="true">
      <Static />
      {/* 進み具合の輪。真上から時計回りに伸びる */}
      <circle
        className="splash__line splash__progress"
        cx={C}
        cy={C}
        r={PROGRESS_R}
        strokeWidth={5}
        strokeLinecap="round"
        transform={`rotate(-90 ${C} ${C})`}
        strokeDasharray={`${len} ${PROGRESS_LEN}`}
      />
      <g className="splash__spin" style={{ animationDuration: "9s" }}>
        <circle
          className="splash__line"
          cx={C}
          cy={C}
          r={122}
          strokeWidth={1.4}
          strokeDasharray="2 7"
          opacity={0.8}
        />
      </g>
      <g className="splash__spin splash__spin--rev" style={{ animationDuration: "5s" }}>
        {INNER.map(([a, b]) => (
          <path key={a} className="splash__line splash__bright" d={arc(98, a, b)} strokeWidth={3} />
        ))}
      </g>
      <circle className="splash__core" cx={C} cy={C} r={88} />
    </svg>
  );
}
