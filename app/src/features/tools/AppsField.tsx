/**
 * 歯車の「道具」: エヴァが開いてよいアプリ(ADR 0123 PR5)。
 * 登録したアプリだけを「〇〇を開いて」で開ける(登録が許可の代わりなので、開くときは聞かない)。
 */
import { useEffect, useState } from "react";
import { api, errText, resolveCore } from "../../api/client";
import { isTauri } from "../settings/shellSettings";
import { addApp, nameFromPath, type AppItem } from "./tools";

/** アプリ(実行ファイル・ショートカット)を選ぶダイアログ。キャンセルなら null */
async function pickApp(): Promise<string | null> {
  const { open } = await import("@tauri-apps/plugin-dialog");
  const picked = await open({
    multiple: false,
    directory: false,
    filters: [{ name: "アプリ", extensions: ["exe", "lnk", "url", "bat", "cmd", "appref-ms"] }],
  });
  return typeof picked === "string" ? picked : null;
}

export function AppsField() {
  const [apps, setApps] = useState<AppItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // 足す途中のアプリ(パスを選んだら名前を決めてもらう)
  const [draft, setDraft] = useState<AppItem | null>(null);

  useEffect(() => {
    void (async () => {
      try {
        const core = await resolveCore();
        setApps((await api<{ apps: AppItem[] }>(core, "/tools/apps")).apps);
      } catch (e) {
        setError(`読み込めませんでした: ${errText(e)}`);
      }
    })();
  }, []);

  /** 一覧を丸ごと送り直す(名前の重なり・パスの確認はコアがする) */
  const save = async (next: AppItem[]): Promise<boolean> => {
    setBusy(true);
    setError(null);
    try {
      const core = await resolveCore();
      const r = await api<{ apps: AppItem[] }>(core, "/tools/apps", {
        method: "PUT",
        body: JSON.stringify({ apps: next }),
      });
      setApps(r.apps);
      return true;
    } catch (e) {
      setError(`変えられませんでした: ${errText(e)}`);
      return false;
    } finally {
      setBusy(false);
    }
  };

  const startAdd = async () => {
    // デスクトップアプリはダイアログで選ぶ。ブラウザ開発ではパスを打つ
    const path = isTauri() ? await pickApp() : "";
    if (path === null) return;
    setDraft({ name: nameFromPath(path), path });
  };

  if (!apps) return <p className="settings__note">{error ?? "読み込み中…"}</p>;
  return (
    <div className="settings__field">
      <span>開いてよいアプリ</span>
      <small className="settings__note">
        「メモ帳を開いて」のように、ここで付けた名前で頼めます。登録していないアプリは開きません。
      </small>
      {apps.length > 0 ? (
        <ul className="settings__list">
          {apps.map((a) => (
            <li key={a.name}>
              <strong className="tools-app__name">{a.name}</strong>
              <code className="settings__path" title={a.path}>
                {a.path}
              </code>
              <button
                className="settings__btn"
                disabled={busy}
                onClick={() => void save(apps.filter((x) => x.name !== a.name))}
              >
                外す
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <small className="settings__note">(まだありません)</small>
      )}
      {draft ? (
        <div className="tools-app__draft">
          <input
            className="settings__input"
            value={draft.name}
            placeholder="呼ぶ名前(例: メモ帳)"
            aria-label="アプリを呼ぶ名前"
            onChange={(e) => setDraft({ ...draft, name: e.target.value })}
          />
          {!isTauri() && (
            <input
              className="settings__input"
              value={draft.path}
              placeholder="アプリの絶対パス(.exe / .lnk)"
              aria-label="アプリのパス"
              onChange={(e) => setDraft({ ...draft, path: e.target.value })}
            />
          )}
          <div className="settings__buttons">
            <button
              className="settings__btn"
              disabled={busy || !draft.name.trim() || !draft.path.trim()}
              onClick={() => void save(addApp(apps, draft)).then((ok) => ok && setDraft(null))}
            >
              登録する
            </button>
            <button className="settings__btn" disabled={busy} onClick={() => setDraft(null)}>
              やめる
            </button>
          </div>
        </div>
      ) : (
        <div className="settings__buttons">
          <button className="settings__btn" disabled={busy} onClick={() => void startAdd()}>
            アプリを足す…
          </button>
        </div>
      )}
      {error && <p className="settings__error">{error}</p>}
    </div>
  );
}
