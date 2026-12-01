/**
 * 設定画面の「調べもの」(ネット検索、ADR 0119)。
 * 日常で変えるもの(検索のしかた・エンジン・Tavily のキー)だけをここに置く。
 * 件数や文字数などの調整値は config.yaml の search:(MAINTENANCE.md の決まり M5)。
 *
 * Tavily のキーはコアが OS の資格情報マネージャーに保存する。画面にもコアの応答にも
 * キーそのものは出さない(「保存済み」かどうかだけ)。
 */
import { useEffect, useState } from "react";
import { api, errText, resolveCore } from "../../api/client";
import { localLine, monthLabel, tavilyLine, type SearchUsage } from "./usage";

type Mode = "off" | "on_request" | "auto";
type Engine = "ddgs" | "tavily";
type SearchStatus = {
  mode: Mode;
  engine: Engine;
  has_tavily_key: boolean;
  active_engine: Engine;
};

const MODES: { value: Mode; label: string; note: string }[] = [
  { value: "off", label: "検索しない", note: "ネットには一切問い合わせません" },
  {
    value: "on_request",
    label: "頼んだときだけ",
    note: "「調べて」と言ったとき・URL を貼ったとき・検索ボタンを押したとき",
  },
  {
    value: "auto",
    label: "おまかせ",
    note: "毎回、検索が要るかを判断します(返事が 1 秒ほど遅くなります)",
  },
];

const ENGINE_LABELS: Record<Engine, string> = {
  ddgs: "DuckDuckGo など(キー不要)",
  tavily: "Tavily(無料で月 1,000 回・キーが要る)",
};

export function SearchSection() {
  const [status, setStatus] = useState<SearchStatus | null>(null);
  const [keyInput, setKeyInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [usage, setUsage] = useState<SearchUsage | null>(null);
  const [usageBusy, setUsageBusy] = useState(false);

  /** 今月の検索の回数を読む。refresh なら Tavily にも聞き直す(コアは 60 秒覚えている) */
  const loadUsage = async (refresh = false) => {
    try {
      const core = await resolveCore();
      setUsage(await api<SearchUsage>(core, `/search/usage${refresh ? "?refresh=true" : ""}`));
    } catch {
      setUsage(null); // 回数が読めなくても設定は使えるので、ここでは知らせない
    }
  };

  /** 「更新」ボタン。押している間はボタンを止める(Tavily に何度も問い合わせないように) */
  const refreshUsage = async () => {
    setUsageBusy(true);
    await loadUsage(true);
    setUsageBusy(false);
  };

  useEffect(() => {
    void (async () => {
      try {
        const core = await resolveCore();
        setStatus(await api<SearchStatus>(core, "/search"));
      } catch (e) {
        setError(`読み込めませんでした: ${errText(e)}`);
        return;
      }
      await loadUsage(); // 設定が読めたら、今月の回数も読む
    })();
  }, []);

  /** 設定を1つ変える。応答の今の設定で画面を描き直す */
  const patch = async (body: Record<string, unknown>) => {
    setBusy(true);
    setError(null);
    try {
      const core = await resolveCore();
      setStatus(
        await api<SearchStatus>(core, "/search", { method: "PATCH", body: JSON.stringify(body) }),
      );
      return true;
    } catch (e) {
      setError(`変えられませんでした: ${errText(e)}`);
      return false;
    } finally {
      setBusy(false);
    }
  };

  const saveKey = async () => {
    if (await patch({ tavily_key: keyInput.trim() })) {
      setKeyInput("");
      void loadUsage(); // 新しいキーで Tavily の使用量を読み直す
    }
  };

  const tavily = tavilyLine(usage?.tavily ?? null);

  return (
    <section>
      <h2>調べもの</h2>
      {!status ? (
        <p className="settings__note">{error ?? "読み込み中…"}</p>
      ) : (
        <>
          <div className="settings__field" role="radiogroup" aria-label="ネット検索のしかた">
            <span>ネット検索のしかた</span>
            {MODES.map((m) => (
              <label key={m.value} className="settings__choice">
                <input
                  type="radio"
                  name="search-mode"
                  checked={status.mode === m.value}
                  disabled={busy}
                  onChange={() => void patch({ mode: m.value })}
                />
                <span>
                  {m.label}
                  <small>{m.note}</small>
                </span>
              </label>
            ))}
          </div>

          <label className="settings__field">
            <span>検索エンジン</span>
            <select
              className="settings__select"
              value={status.engine}
              disabled={busy}
              onChange={(e) => void patch({ engine: e.target.value })}
            >
              {(Object.keys(ENGINE_LABELS) as Engine[]).map((k) => (
                <option key={k} value={k}>
                  {ENGINE_LABELS[k]}
                </option>
              ))}
            </select>
          </label>

          {status.engine === "tavily" && (
            <div className="settings__field">
              <span>Tavily のキー {status.has_tavily_key ? "(保存済み)" : "(未設定)"}</span>
              <input
                className="settings__input"
                type="password"
                autoComplete="off"
                placeholder={status.has_tavily_key ? "新しいキーで置き換える" : "tvly-…"}
                value={keyInput}
                onChange={(e) => setKeyInput(e.target.value)}
              />
              <div className="settings__buttons">
                <button
                  className="settings__btn"
                  disabled={busy || !keyInput.trim()}
                  onClick={() => void saveKey()}
                >
                  保存
                </button>
                {status.has_tavily_key && (
                  <button
                    className="settings__btn"
                    disabled={busy}
                    onClick={() => void patch({ clear_tavily_key: true })}
                  >
                    キーを消す
                  </button>
                )}
              </div>
              <p className="settings__note">
                キーは Windows の資格情報マネージャーに保存し、画面や設定ファイルには残しません。
                キーは tavily.com で無料登録すると作れます。
              </p>
            </div>
          )}

          <dl className="settings__info">
            <dt>使用中</dt>
            <dd>
              {ENGINE_LABELS[status.active_engine]}
              {status.engine === "tavily" &&
                status.active_engine !== "tavily" &&
                "(キーが無いので代わりに使っています)"}
            </dd>
          </dl>

          {usage && (
            <div className="settings__field search-usage">
              <span>今月の検索の回数</span>
              {tavily && (
                <>
                  <div className={`search-usage__line search-usage__line--${tavily.level}`}>
                    Tavily の数え: {tavily.text}
                    {tavily.level === "warn" && " もうすぐ上限です"}
                    {tavily.level === "over" && " 上限に達しました"}
                  </div>
                  {tavily.ratio != null && (
                    <div
                      className={`search-usage__bar search-usage__bar--${tavily.level}`}
                      role="meter"
                      aria-label="Tavily の使用量"
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={Math.round(tavily.ratio * 100)}
                    >
                      <div style={{ width: `${tavily.ratio * 100}%` }} />
                    </div>
                  )}
                </>
              )}
              {usage.tavily_error && (
                <div className="search-usage__line search-usage__line--warn">
                  Tavily の使用量を読めませんでした: {usage.tavily_error}
                </div>
              )}
              <div className="search-usage__line">
                このパソコンの記録({monthLabel(usage.month)}): {localLine(usage.local)}
              </div>
              <div className="settings__buttons">
                <button
                  className="settings__btn"
                  disabled={usageBusy}
                  onClick={() => void refreshUsage()}
                >
                  更新
                </button>
              </div>
              <p className="settings__note">
                Tavily の無料枠は月 1,000 回です。Tavily の数えが正で、Tavily
                の請求期間ごとに戻ります(カレンダーの月とずれることがあります)。上限を超えると
                Tavily の検索は失敗するので、そのときはエンジンを DuckDuckGo
                などに切り替えてください。
              </p>
            </div>
          )}

          <p className="settings__note">
            外へ出るのは検索語だけで、会話や記憶は送りません。使った検索語と出典は返事の下に出ます。
            件数や文字数は config.yaml の search: で変えられます。
          </p>
        </>
      )}
      {status && error && <p className="settings__error">{error}</p>}
    </section>
  );
}
