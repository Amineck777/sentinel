/**
 * 歯車「記憶と知識」の、手元の資料(知識)の欄。読むフォルダの足し引きと、返事での使い方。
 * 調整値(塊の大きさ・近さの上限など)は config.yaml の knowledge:(MAINTENANCE.md の決まり M5)。
 */
import { useState } from "react";
import { pickFolder } from "../settings/pickFolder";
import { isTauri } from "../settings/shellSettings";
import { addRoot, removeRoot } from "../tools/folders";
import { KNOWLEDGE_MODES, knowledgeNotes, knowledgeSummary, useKnowledge } from "./knowledge";
import { localTime } from "./memoryApi";

export function KnowledgeFields() {
  const { status, error, busy, change, refresh } = useKnowledge();
  const [typed, setTyped] = useState(""); // ブラウザ開発ではダイアログが無いので、パスを打って足す

  if (!status) return <p className="settings__note">{error ?? "読み込み中…"}</p>;
  const add = (path: string | null) => {
    if (path) void change({ roots: addRoot(status.roots, path) });
  };
  return (
    <>
      <div className="settings__field">
        <span>手元の資料のフォルダ</span>
        <small className="settings__note">
          メモやマニュアル(.md と .txt)を読んで、出典つきで答えます。
          マスターについての記憶とは混ぜません。元のファイルには何も書きません。
        </small>
        {status.roots.length > 0 && (
          <ul className="settings__list">
            {status.roots.map((r) => (
              <li key={r}>
                <code className="settings__path">{r}</code>
                <button
                  className="settings__btn"
                  disabled={busy}
                  onClick={() => void change({ roots: removeRoot(status.roots, r) })}
                >
                  外す
                </button>
              </li>
            ))}
          </ul>
        )}
        <div className="settings__buttons">
          {isTauri() ? (
            <button
              className="settings__btn"
              disabled={busy}
              onClick={() => void pickFolder().then(add)}
            >
              フォルダを足す…
            </button>
          ) : (
            <>
              <input
                className="settings__input"
                value={typed}
                placeholder="フォルダの絶対パス"
                aria-label="手元の資料のフォルダ"
                onChange={(e) => setTyped(e.target.value)}
              />
              <button
                className="settings__btn"
                disabled={busy || !typed.trim()}
                onClick={() => {
                  add(typed);
                  setTyped("");
                }}
              >
                足す
              </button>
            </>
          )}
          {status.roots.length > 0 && (
            <button
              className="settings__btn"
              disabled={busy || status.running}
              onClick={() => void refresh()}
            >
              今すぐ読み直す
            </button>
          )}
        </div>
        {(status.roots.length > 0 || status.running) && (
          <small className="settings__note" role="status">
            {knowledgeSummary(status)}
            {!status.running && status.last && `・${localTime(status.last.at)}`}
          </small>
        )}
        {knowledgeNotes(status).map((n) => (
          <small key={n} className="settings__error">
            {n}
          </small>
        ))}
        {error && <small className="settings__error">{error}</small>}
      </div>
      <div className="settings__field" role="radiogroup" aria-label="手元の資料の使い方">
        <span>手元の資料の使い方</span>
        {KNOWLEDGE_MODES.map((m) => (
          <label key={m.value} className="settings__choice">
            <input
              type="radio"
              name="knowledge-mode"
              checked={status.mode === m.value}
              disabled={busy}
              onChange={() => void change({ mode: m.value })}
            />
            <span>
              {m.label}
              <small>{m.note}</small>
            </span>
          </label>
        ))}
      </div>
    </>
  );
}
