/**
 * 歯車の「道具」: 道具ごとのオン・オフと承認の段階(ADR 0123 PR5)。
 * 段階の決まり(消す道具は毎回・読むだけは聞かない)はコアが決め、選べる段階だけが届く。
 */
import { useEffect, useState } from "react";
import { api, errText, resolveCore } from "../../api/client";
import { LEVEL_LABELS, levelText, toolName, type Level, type ToolSetting } from "./tools";

export function ToolList() {
  const [tools, setTools] = useState<ToolSetting[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void (async () => {
      try {
        const core = await resolveCore();
        const r = await api<{ tools: ToolSetting[] }>(core, "/tools/settings");
        setTools(r.tools);
      } catch (e) {
        setError(`読み込めませんでした: ${errText(e)}`);
      }
    })();
  }, []);

  /** 1つの道具の設定を変え、コアが返した値で一覧を置き換える */
  const change = async (id: string, body: { enabled?: boolean; level?: Level }) => {
    setError(null);
    try {
      const core = await resolveCore();
      const t = await api<ToolSetting>(core, `/tools/settings/${encodeURIComponent(id)}`, {
        method: "PUT",
        body: JSON.stringify(body),
      });
      setTools((prev) => prev?.map((x) => (x.id === id ? t : x)) ?? null);
    } catch (e) {
      setError(`変えられませんでした: ${errText(e)}`);
    }
  };

  if (!tools) return <p className="settings__note">{error ?? "読み込み中…"}</p>;
  return (
    <div className="settings__field">
      <span>使う道具と、許可の聞き方</span>
      <small className="settings__note">
        オフにした道具は、頼まれても使いません。ゴミ箱へ送るなど取り返しのつかないものは、
        いつも毎回聞きます。
      </small>
      <ul className="tools-list">
        {tools.map((t) => (
          <li key={t.id} className={t.enabled ? undefined : "tools-list__off"}>
            <label className="tools-list__name">
              <input
                type="checkbox"
                checked={t.enabled}
                onChange={(e) => void change(t.id, { enabled: e.target.checked })}
              />
              <span>
                {toolName(t.id)}
                {t.network && <em className="tools-list__badge">外へ出る</em>}
                <small>{t.description}</small>
              </span>
            </label>
            {t.levels.length > 1 && t.level ? (
              <select
                className="settings__select"
                value={t.level}
                disabled={!t.enabled}
                aria-label={`${toolName(t.id)}の許可の聞き方`}
                onChange={(e) => void change(t.id, { level: e.target.value as Level })}
              >
                {t.levels.map((lv) => (
                  <option key={lv} value={lv}>
                    {LEVEL_LABELS[lv]}
                  </option>
                ))}
              </select>
            ) : (
              <small className="tools-list__level">{levelText(t)}</small>
            )}
          </li>
        ))}
      </ul>
      {error && <p className="settings__error">{error}</p>}
    </div>
  );
}
