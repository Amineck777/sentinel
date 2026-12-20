import { memo } from "react";
import {
  dashOffset,
  detailLines,
  RING_CIRC,
  RING_R,
  ringsFrom,
  speedBadge,
  type Vitals,
} from "./vitalsMath";

/**
 * チャット窓の帯に出す PC の様子(ADR 0128 PR3)。CPU・RAM・GPU・VRAM の小さなリング4つと、
 * 返事の速さ(t/s)。マウスを乗せると、モデルの GPU 載りなどの詳しい説明が出る(title)。
 *
 * 軽さ: 2秒に1回 stroke-dashoffset が変わるだけで、アニメーションはしない(設計 ⑧)。
 * 色はテーマの変数(--accent / --warn / --danger)に任せるので、いつものテーマでも HUD でも使える。
 */
export const VitalsRings = memo(function VitalsRings(props: { vitals: Vitals }) {
  const { vitals } = props;
  const rings = ringsFrom(vitals);
  const title = detailLines(vitals).join("\n");
  const badge = speedBadge(vitals);
  return (
    <span className="vitals" title={title} aria-label={`PC の様子: ${title}`}>
      {rings.map((r) => (
        <span key={r.id} className={`vitals__item vitals__item--${r.tone}`}>
          <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
            <circle className="vitals__track" cx="9" cy="9" r={RING_R} />
            <circle
              className="vitals__fill"
              cx="9"
              cy="9"
              r={RING_R}
              strokeDasharray={RING_CIRC}
              strokeDashoffset={dashOffset(r.percent)}
              /* 12時の位置から時計回りに塗る */
              transform="rotate(-90 9 9)"
            />
          </svg>
          <span className="vitals__label">{r.label}</span>
          <span className="vitals__value">{r.percent == null ? "—" : Math.round(r.percent)}</span>
        </span>
      ))}
      {badge && <span className="vitals__speed">{badge}</span>}
    </span>
  );
});
