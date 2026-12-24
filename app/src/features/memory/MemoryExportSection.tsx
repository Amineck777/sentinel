/**
 * 歯車 → エヴァの行動 →「記憶と知識」。記憶を Markdown のフォルダへ書き出す設定と、
 * 手元の資料を読み込む設定(KnowledgeFields)。書き出しは
 * 片道なので、書き出したファイルを直しても記憶は変わらない(直したファイルは上書きもしない)。
 */
import { useEffect, useState } from "react";
import { api, errText, resolveCore } from "../../api/client";
import { isTauri } from "../settings/shellSettings";
import { pickFolder } from "../settings/pickFolder";
import { KnowledgeFields } from "./KnowledgeFields";
import { localTime } from "./memoryApi";
import { exportSummary, exportWarning, type ExportInfo, type ExportResult } from "./memoryExport";

export function MemoryExportSection() {
  const [info, setInfo] = useState<ExportInfo | null>(null);
  const [dir, setDir] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const show = (got: ExportInfo) => {
    setInfo(got);
    setDir(got.dir);
  };

  useEffect(() => {
    // 開いたときに1回読む
    let alive = true;
    void resolveCore()
      .then((core) => api<ExportInfo>(core, "/memory/export"))
      .then((got) => alive && show(got))
      .catch((e: unknown) => alive && setError(`読み込めませんでした: ${errText(e)}`));
    return () => {
      alive = false;
    };
  }, []);

  const patch = async (body: { dir?: string; nightly?: boolean }) => {
    setBusy(true);
    setError(null);
    try {
      const core = await resolveCore();
      show(
        await api<ExportInfo>(core, "/memory/export/settings", {
          method: "PATCH",
          body: JSON.stringify(body),
        }),
      );
    } catch (e) {
      setError(`変更できませんでした: ${errText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const exportNow = async () => {
    setBusy(true);
    setError(null);
    const core = await resolveCore();
    try {
      await api<ExportResult>(core, "/memory/export", { method: "POST" });
    } catch (e) {
      setError(`書き出せませんでした: ${errText(e)}`);
    }
    // うまくいっても失敗しても、前回の結果(下の1行)を読み直す
    try {
      show(await api<ExportInfo>(core, "/memory/export"));
    } catch {
      // 読み直せないだけなら、前の表示のままにする
    }
    setBusy(false);
  };

  if (!info) {
    return (
      <section>
        <h2>記憶と知識</h2>
        <p className="settings__note">{error ?? "読み込み中…"}</p>
      </section>
    );
  }
  const last = info.last;
  const custom = info.dir !== info.dir_default;
  return (
    <section>
      <h2>記憶と知識</h2>
      <p className="settings__note">
        記憶を1件ずつ Markdown のファイルに書き出します。
        読み返しや控えのためのもので、ファイルを直しても記憶は変わりません。
      </p>
      <div className="settings__field">
        <span>書き出し先</span>
        {isTauri() ? (
          <code className="settings__path">{info.dir}</code>
        ) : (
          // ブラウザ開発ではフォルダを選ぶ画面が無いので、パスを打つ
          <input
            className="settings__input"
            value={dir}
            disabled={busy}
            aria-label="書き出し先"
            onChange={(e) => setDir(e.target.value)}
            onBlur={() => dir !== info.dir && void patch({ dir })}
          />
        )}
        {info.warnings.map((w) => (
          <small key={w} className="settings__error">
            {exportWarning(w)}
          </small>
        ))}
        <div className="settings__buttons">
          {isTauri() && (
            <button
              className="settings__btn"
              disabled={busy}
              onClick={() => void pickFolder().then((p) => (p ? patch({ dir: p }) : undefined))}
            >
              フォルダを選ぶ…
            </button>
          )}
          {custom && (
            <button
              className="settings__btn"
              disabled={busy}
              onClick={() => void patch({ dir: "" })}
            >
              既定に戻す
            </button>
          )}
          <button className="settings__btn" disabled={busy} onClick={() => void exportNow()}>
            {busy ? "お待ちください…" : "今すぐ書き出す"}
          </button>
        </div>
      </div>
      <label className="settings__row">
        <span>夜の振り返りのときに、変わった分を書き出す</span>
        <input
          type="checkbox"
          checked={info.nightly}
          disabled={busy}
          onChange={(e) => void patch({ nightly: e.target.checked })}
        />
      </label>
      {info.nightly && !info.ready && (
        <p className="settings__note">
          書き出し先を選ぶか、一度「今すぐ書き出す」を押すと、次の夜から働きます。
        </p>
      )}
      {last && (
        <p className="settings__note">
          前回: {localTime(last.at)}・{exportSummary(last)}
        </p>
      )}
      {!!last?.edited_files?.length && (
        <details className="settings__note">
          <summary>直されたファイル</summary>
          <ul className="settings__list">
            {last.edited_files.map((f) => (
              <li key={f}>
                <code className="settings__path">{f}</code>
              </li>
            ))}
          </ul>
          書き出したままの中身に戻すには、ファイルを消してからもう一度書き出してください。
        </details>
      )}
      {error && <p className="settings__error">{error}</p>}
      <KnowledgeFields />
    </section>
  );
}
