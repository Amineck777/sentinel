/**
 * 設定画面の「道具」(ADR 0123)。
 * - 道具ごとのオン・オフと承認の段階(ToolList。PR5)
 * - ファイルの道具が触ってよいフォルダの足し引き(この部品。PR4)
 * - 開いてよいアプリ(AppsField)、動いているタイマーと最近の記録(ToolActivity。PR5)
 * 調整する値(待ち時間・文字数など)は config.yaml の tools:(MAINTENANCE.md の決まり M5)。
 */
import { useEffect, useState } from "react";
import { api, errText, resolveCore } from "../../api/client";
import { isTauri } from "../settings/shellSettings";
import { AppsField } from "./AppsField";
import { addRoot, removeRoot, type FilesStatus } from "./folders";
import { ToolActivity } from "./ToolActivity";
import { ToolList } from "./ToolList";

/** フォルダを選ぶダイアログ(デスクトップアプリだけ)。キャンセルなら null */
async function pickFolder(): Promise<string | null> {
  const { open } = await import("@tauri-apps/plugin-dialog");
  const picked = await open({ multiple: false, directory: true });
  return typeof picked === "string" ? picked : null;
}

export function ToolsSection() {
  const [files, setFiles] = useState<FilesStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // ブラウザ開発ではダイアログが無いので、パスを打って足す
  const [typed, setTyped] = useState("");

  useEffect(() => {
    void (async () => {
      try {
        const core = await resolveCore();
        setFiles(await api<FilesStatus>(core, "/tools/files"));
      } catch (e) {
        setError(`読み込めませんでした: ${errText(e)}`);
      }
    })();
  }, []);

  /** 一覧を丸ごと送り直す。空の一覧なら既定に戻る */
  const save = async (roots: string[]) => {
    setBusy(true);
    setError(null);
    try {
      const core = await resolveCore();
      setFiles(
        await api<FilesStatus>(core, "/tools/files", {
          method: "PUT",
          body: JSON.stringify({ roots }),
        }),
      );
    } catch (e) {
      setError(`変えられませんでした: ${errText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const add = async (path: string | null) => {
    if (!path || !files) return;
    // 既定のままなら、既定のフォルダも残したまま足す
    await save(addRoot(files.roots, path));
  };

  return (
    <section>
      <h2>道具</h2>
      <ToolList />
      {!files ? (
        <p className="settings__note">{error ?? "読み込み中…"}</p>
      ) : (
        <>
          <div className="settings__field">
            <span>ファイルの道具が触ってよいフォルダ</span>
            <small className="settings__note">
              エヴァが探す・読む・メモを作る・移す・ゴミ箱へ送るのは、このフォルダの中だけです。
              書き換えと削除は、毎回マスターに許可を聞きます。
            </small>
            <ul className="settings__list">
              {files.roots.map((r) => (
                <li key={r}>
                  <code className="settings__path">{r}</code>
                  {files.custom && (
                    <button
                      className="settings__btn"
                      disabled={busy}
                      onClick={() => void save(removeRoot(files.roots, r))}
                    >
                      外す
                    </button>
                  )}
                </li>
              ))}
            </ul>
            {!files.custom && (
              <small className="settings__note">
                (既定のフォルダです。初めて使うときに作ります)
              </small>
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
                    onChange={(e) => setTyped(e.target.value)}
                  />
                  <button
                    className="settings__btn"
                    disabled={busy || !typed.trim()}
                    onClick={() => void add(typed).then(() => setTyped(""))}
                  >
                    足す
                  </button>
                </>
              )}
              {files.custom && (
                <button className="settings__btn" disabled={busy} onClick={() => void save([])}>
                  既定に戻す
                </button>
              )}
            </div>
          </div>
          {error && <p className="settings__error">{error}</p>}
        </>
      )}
      <AppsField />
      <ToolActivity />
    </section>
  );
}
