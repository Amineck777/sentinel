/**
 * 窓の下のふちの細い弧(ADR 0128 PR2)。顔・胸から上の構図では足元の声の輪が写らないので、
 * 代わりにこれで「話している・聞いている・考え中」を見せる。SVG と CSS だけで描く。
 *
 * - 話している … 弧が明るくなり、ゆっくり脈打つ(opacity の CSS アニメーション)
 * - 聞いている … マイクの音量で弧が上へ少し伸びる(transform: scaleY。値は --lv)
 * - 考え中   … 弧がゆっくり明滅する
 * - つながらない … 琥珀色
 * 音量の細かい波は足元の輪(three.js)に任せ、こちらは軽さ優先で形を 1 つだけ動かす。
 * クリックは下のアプリへ通す(pointer-events: none)。
 */
import type { AvatarState } from "./cueChannel";

export function VoiceArc(props: { state: AvatarState; level: number }) {
  const { state, level } = props;
  return (
    <div
      className={`avatar-voice-arc avatar-voice-arc--${state}`}
      style={{ ["--lv" as string]: Math.min(1, Math.max(0, level)).toFixed(2) }}
      aria-hidden="true"
    >
      <svg viewBox="0 0 200 24" preserveAspectRatio="none">
        <path className="avatar-voice-arc__line" d="M4 22 Q100 -6 196 22" />
        <path className="avatar-voice-arc__glow" d="M40 22 Q100 2 160 22" />
      </svg>
    </div>
  );
}
