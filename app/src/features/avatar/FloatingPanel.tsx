import { useEffect, useState } from "react";
import { formatLeft, type AvatarPanel } from "../panels/panelBoard";
import { openExternal } from "../search/sources";
import { HIT_CLASS } from "./useClickThrough";

/**
 * アバター窓の浮かぶパネル(ADR 0128 PR4)。調べもの・道具の結果・タイマーのうち、
 * チャット窓が「いま出す」と決めた1枚を、アバターの左下に小さく出す。
 *
 * - 出典は押すと既定のブラウザで開く(クリックが下のアプリへ抜けないよう HIT_CLASS を付ける)
 * - × で閉じる。閉じたパネル(同じ id)はもう出さない。新しい出来事が来れば出る
 * - タイマーは1秒ごとに残りを書き換える。窓が隠れている間は数えない(軽さの約束)
 */
export function FloatingPanel(props: { panel: AvatarPanel | null }) {
  const { panel } = props;
  const [dismissed, setDismissed] = useState<string | null>(null);
  if (!panel || panel.id === dismissed) return null;
  return (
    <section
      className={`float-panel float-panel--${panel.type} ${HIT_CLASS}`}
      aria-live="polite"
      aria-label={LABEL[panel.type]}
    >
      <header className="float-panel__head">
        <span className="float-panel__kind">{LABEL[panel.type]}</span>
        <button
          type="button"
          className="float-panel__close"
          aria-label="閉じる"
          title="閉じる"
          onClick={() => setDismissed(panel.id)}
        >
          ×
        </button>
      </header>
      {panel.type === "search" && <SearchBody panel={panel} />}
      {panel.type === "tool" && (
        <p className={`float-panel__line ${panel.ok ? "" : "float-panel__line--bad"}`}>
          <span className="float-panel__mark" aria-hidden="true">
            {panel.ok ? "✓" : "!"}
          </span>
          {panel.what}
          {!panel.ok && <span className="float-panel__note">(うまくいきませんでした)</span>}
        </p>
      )}
      {panel.type === "timer" && <TimerBody label={panel.label} dueAt={panel.dueAt} />}
    </section>
  );
}

const LABEL: Record<AvatarPanel["type"], string> = {
  search: "調べもの",
  tool: "道具",
  timer: "タイマー",
};

function SearchBody(props: { panel: Extract<AvatarPanel, { type: "search" }> }) {
  const { panel } = props;
  const topic = panel.query ?? panel.url ?? "";
  return (
    <>
      <p className="float-panel__line">
        {panel.state === "searching" && <span className="float-panel__spin" aria-hidden="true" />}
        <span className="float-panel__query">{topic}</span>
        {panel.state === "searching" && <span className="float-panel__note">調べています</span>}
        {panel.state === "error" && (
          <span className="float-panel__note float-panel__line--bad">調べられませんでした</span>
        )}
      </p>
      {panel.sources.length > 0 && (
        <ol className="float-panel__sources">
          {panel.sources.map((s) => (
            <li key={s.n}>
              <button
                type="button"
                className="float-panel__source"
                title={`${s.title}\n${s.url}`}
                onClick={() => void openExternal(s.url)}
              >
                <span className="float-panel__n">{s.n}</span>
                <span className="float-panel__title">{s.title}</span>
                <span className="float-panel__domain">{s.domain}</span>
              </button>
            </li>
          ))}
        </ol>
      )}
    </>
  );
}

function TimerBody(props: { label: string; dueAt: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    // 1秒ごとに残りを数え直す。隠れている間は数えない(見えたらすぐ合わせる)
    const id = window.setInterval(() => {
      if (!document.hidden) setNow(Date.now());
    }, 1000);
    return () => window.clearInterval(id);
  }, []);
  const left = props.dueAt - now;
  return (
    <p className="float-panel__line float-panel__timer">
      <span className="float-panel__left">{formatLeft(left)}</span>
      {props.label && <span className="float-panel__query">{props.label}</span>}
    </p>
  );
}
