/**
 * 歯車の「道具」: 動いているタイマーと、最近の道具の記録(ADR 0123 PR5)。
 * 歯車を開いたときに読み、タイマーの残りは画面の側で1秒ずつ減らす(コアへは聞き直さない)。
 */
import { useEffect, useState } from "react";
import { api, errText, resolveCore } from "../../api/client";
import {
  argsText,
  leftText,
  shortTime,
  statusText,
  toolName,
  type TimerItem,
  type ToolCallItem,
} from "./tools";

type History = { calls: ToolCallItem[] };

export function ToolActivity() {
  const [timers, setTimers] = useState<TimerItem[]>([]);
  const [calls, setCalls] = useState<ToolCallItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // 開いた時刻からの経過秒(タイマーの残りをその分だけ減らして見せる)
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    void (async () => {
      try {
        const core = await resolveCore();
        const [t, h] = await Promise.all([
          api<{ timers: TimerItem[] }>(core, "/tools/timers"),
          api<History>(core, "/tools/history?limit=15"),
        ]);
        setTimers(t.timers);
        setCalls(h.calls);
      } catch (e) {
        setError(`読み込めませんでした: ${errText(e)}`);
      }
    })();
    const id = window.setInterval(() => setElapsed((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, []);

  const stop = async (id: string) => {
    setError(null);
    try {
      const core = await resolveCore();
      const r = await api<{ timers: TimerItem[] }>(core, `/tools/timers/${id}`, {
        method: "DELETE",
      });
      setElapsed(0);
      setTimers(r.timers);
    } catch (e) {
      setError(`止められませんでした: ${errText(e)}`);
    }
  };

  const running = timers.filter((t) => t.seconds_left - elapsed > 0);
  return (
    <>
      {running.length > 0 && (
        <div className="settings__field">
          <span>動いているタイマー</span>
          <ul className="settings__list">
            {running.map((t) => (
              <li key={t.id}>
                <span className="tools-timer">
                  {t.label || "タイマー"}
                  <small>あと {leftText(t.seconds_left - elapsed)}</small>
                </span>
                <button className="settings__btn" onClick={() => void stop(t.id)}>
                  止める
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      <details className="tools-history">
        <summary>最近の道具の記録</summary>
        {!calls ? (
          <p className="settings__note">{error ?? "読み込み中…"}</p>
        ) : calls.length === 0 ? (
          <p className="settings__note">(まだありません)</p>
        ) : (
          <ul>
            {calls.map((c) => (
              <li key={c.id} className={`tools-history__item tools-history__item--${c.status}`}>
                <time>{shortTime(c.started_at)}</time>
                <span>{toolName(c.tool_id)}</span>
                <em>{statusText(c.status)}</em>
                <small title={c.error ?? undefined}>{argsText(c.arguments)}</small>
              </li>
            ))}
          </ul>
        )}
      </details>
      {error && calls && <p className="settings__error">{error}</p>}
    </>
  );
}
