/**
 * チャット窓左上の「声のアイコン」(ADR 0128)。エヴァが話す・マスターの声を聞いている間、
 * 中心のまわりの棒が声の大きさで波打つ。考え中は外の弧が回り、つながらないときは琥珀色。
 *
 * 軽さのために:
 * - 棒は最初に 1 回だけ React で描き、あとは requestAnimationFrame の中で属性を直接書き換える
 *   (毎フレーム React の描き直しを通さない)
 * - 波打つのは話す・聞く間だけ。静かになったら棒を縮めきってループを止める
 * - 書き換えは「ふつう」約 30 回/秒・「少なめ」約 15 回/秒。「止める」と Windows の
 *   アニメーション効果オフでは動かさない(状態の色だけ変わる)
 * - 窓が隠れている間はブラウザが requestAnimationFrame を止めるので、何もしなくても止まる
 */
import { memo, useEffect, useRef } from "react";
import type { CueState } from "../avatar/cueChannel";
import { effectiveMotion, type HudMotion } from "../../theme/theme";
import {
  BARS,
  FRAME_MS,
  INNER_R,
  MIN_LEN,
  barEnd,
  barLength,
  smoothLevel,
  wavesIn,
} from "./voiceCoreMath";

/** 状態ごとの読み上げ用の名前(画面読み上げソフト向け。見た目には出さない) */
const STATE_LABEL: Record<CueState, string> = {
  idle: "待機中",
  listening: "聞いています",
  thinking: "考え中",
  speaking: "話しています",
  error: "つながっていません",
};

const START = Array.from({ length: BARS }, (_, i) => barEnd(i, MIN_LEN));

export const VoiceCore = memo(function VoiceCore(props: {
  state: CueState;
  /** 今の声の大きさ 0〜1 を返す。毎フレーム呼ぶので軽い関数にする */
  level: () => number;
  /** 歯車の「HUD の動き」。Windows のアニメーション効果オフなら、これに関係なく止める */
  motion: HudMotion;
}) {
  const { state, level } = props;
  const lines = useRef<(SVGLineElement | null)[]>([]);
  // 最新の level 関数を、ループを作り直さずに読むための入れ物
  const levelRef = useRef(level);
  useEffect(() => {
    levelRef.current = level;
  }, [level]);

  useEffect(() => {
    const motion = effectiveMotion(props.motion);
    if (motion === "off") return; // 動かさない(棒は最短のまま)
    const step = FRAME_MS[motion];
    let raf = 0;
    let last = 0;
    let smooth = 0;
    const tick = (now: number) => {
      raf = 0;
      if (now - last >= step) {
        last = now;
        const target = wavesIn(state) ? levelRef.current() : 0;
        smooth = smoothLevel(smooth, target);
        const t = now / 1000;
        lines.current.forEach((el, i) => {
          if (!el) return;
          const p = barEnd(i, barLength(i, t, smooth));
          el.setAttribute("x2", p.x.toFixed(2));
          el.setAttribute("y2", p.y.toFixed(2));
        });
      }
      // 話す・聞く間は回し続け、それ以外は棒が縮みきったら止める
      if (wavesIn(state) || smooth > 0) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => {
      if (raf) cancelAnimationFrame(raf);
    };
  }, [state, props.motion]);

  return (
    <span className={`voice-core voice-core--${state}`} role="img" aria-label={STATE_LABEL[state]}>
      <svg width="30" height="30" viewBox="0 0 40 40" aria-hidden="true">
        {/* 外の点線の輪。考え中だけ、上に重ねた弧が回る(起動画面のリングと同じ言葉) */}
        <circle className="voice-core__ring" cx="20" cy="20" r="18.5" />
        <g className="voice-core__spin">
          <path className="voice-core__arc" d="M20 1.5 A18.5 18.5 0 0 1 38.5 20" />
        </g>
        {START.map((p, i) => {
          const a = (i / BARS) * Math.PI * 2;
          return (
            <line
              key={i}
              ref={(el) => {
                lines.current[i] = el;
              }}
              className="voice-core__bar"
              x1={20 + INNER_R * Math.sin(a)}
              y1={20 - INNER_R * Math.cos(a)}
              x2={p.x}
              y2={p.y}
            />
          );
        })}
        <circle className="voice-core__dot" cx="20" cy="20" r="4.5" />
      </svg>
    </span>
  );
});
