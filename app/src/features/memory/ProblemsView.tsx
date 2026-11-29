import { useEffect, useState } from "react";
import type { CoreInfo } from "../../api/client";
import { errText } from "./MemoryApp";
import { call, localTime, type Problems } from "./memoryApi";

/**
 * 不具合の記録。アプリのエラーは記憶にしない(2026-11-29 の決定)ので、記憶とは別にここで見る。
 * - 返答のエラー(観測ログ turn_logs の error)
 * - 失敗した記憶づくり(memory_jobs の failed)
 */
export function ProblemsView(props: { core: CoreInfo }) {
  const [data, setData] = useState<Problems | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    call<Problems>(props.core, "/problems").then(
      (d) => alive && setData(d),
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [props.core]);

  if (error) return <p className="mem-error">{error}</p>;
  if (!data) return <p className="mem-empty">読み込んでいます…</p>;

  return (
    <section className="mem-page" aria-label="不具合の記録">
      <h2>返答のエラー({data.turns.length}件)</h2>
      {data.turns.length === 0 ? (
        <p className="mem-dim">ありません</p>
      ) : (
        <table className="mem-table">
          <thead>
            <tr>
              <th>日時</th>
              <th>キャラ</th>
              <th>モデル</th>
              <th>内容</th>
            </tr>
          </thead>
          <tbody>
            {data.turns.map((t) => (
              <tr key={t.id}>
                <td>{localTime(t.started_at)}</td>
                <td>{t.character_id ?? "汎用"}</td>
                <td>{t.model}</td>
                <td>{t.error}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h2>失敗した記憶づくり({data.memory_jobs.length}件)</h2>
      {data.memory_jobs.length === 0 ? (
        <p className="mem-dim">ありません</p>
      ) : (
        <table className="mem-table">
          <thead>
            <tr>
              <th>日時</th>
              <th>キャラ</th>
              <th>モデル</th>
              <th>内容</th>
            </tr>
          </thead>
          <tbody>
            {data.memory_jobs.map((j) => (
              <tr key={j.id}>
                <td>{localTime(j.started_at)}</td>
                <td>{j.character_id ?? "汎用"}</td>
                <td>{j.model}</td>
                <td>{j.error}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
