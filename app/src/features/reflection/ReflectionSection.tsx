/**
 * 歯車 → エヴァの行動 →「夜の振り返り」(ADR 0129)。
 * 毎日触るもの(使う/使わない・申し送り・学習データの候補・書き出し先・今すぐ振り返る)だけを置く。
 * 何分さわらないと始めるか、などの調整値は config.yaml の reflection:(MAINTENANCE.md「夜の振り返り」)。
 * 結果の中身は記憶の窓の「〇〇の様子」で見る。
 */
import { useCallback, useEffect, useState } from "react";
import { api, errText, resolveCore } from "../../api/client";
import {
  runStatusText,
  runSummary,
  statusLine,
  type ReflectionInfo,
  type ReflectionSettings,
} from "./reflection";

export function ReflectionSection(props: { characterName: string }) {
  const [info, setInfo] = useState<ReflectionInfo | null>(null);
  const [dir, setDir] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(async () => {
    const core = await resolveCore();
    const got = await api<ReflectionInfo>(core, "/reflection");
    setInfo(got);
    setDir(got.settings.export_dir);
  }, []);
  useEffect(() => {
    // 開いたときに1回読む(読み終わってから state に入れる)
    let alive = true;
    void resolveCore()
      .then((core) => api<ReflectionInfo>(core, "/reflection"))
      .then((got) => {
        if (!alive) return;
        setInfo(got);
        setDir(got.settings.export_dir);
      })
      .catch((e: unknown) => alive && setError(`読み込めませんでした: ${errText(e)}`));
    return () => {
      alive = false;
    };
  }, []);

  const run = async (what: string, fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await fn();
      await load();
    } catch (e) {
      setError(`${what}できませんでした: ${errText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const patch = (body: Partial<ReflectionSettings>) =>
    run("変更", async () => {
      const core = await resolveCore();
      await api(core, "/reflection/settings", { method: "PATCH", body: JSON.stringify(body) });
    });

  const startNow = () =>
    run("開始", async () => {
      const core = await resolveCore();
      const r = await api<{ started: boolean; reason?: string }>(core, "/reflection/run", {
        method: "POST",
      });
      if (r.started) {
        setMessage("振り返りを始めました。話しかけると止まり、あとで続きから進めます");
      } else {
        const why: Record<string, string> = {
          running: "もう振り返っています",
          busy: "返事を作っている間は始められません",
          no_character: "キャラを選んでいません",
        };
        setMessage(why[r.reason ?? ""] ?? `始められませんでした(${r.reason ?? "?"})`);
      }
    });

  if (!info) {
    return (
      <section>
        <h2>夜の振り返り</h2>
        <p className="settings__note">{error ?? "読み込み中…"}</p>
      </section>
    );
  }
  const s = info.settings;
  const last = info.runs[0];
  const name = props.characterName.trim() || "キャラ";
  return (
    <section>
      <h2>夜の振り返り</h2>
      <p className="settings__note">
        夜、{name}がその日の会話を読み返し、記憶を片付け、口調のぶれを測って翌日の申し送りにします。
        中身は記憶の窓の「様子」→「夜の振り返り」で見られ、決めることは「確認待ち」に出ます。
      </p>
      <label className="settings__row">
        <span>夜に振り返る</span>
        <input
          type="checkbox"
          checked={s.enabled}
          disabled={busy}
          onChange={(e) => void patch({ enabled: e.target.checked })}
        />
      </label>
      <label className="settings__row">
        <span>翌日の申し送りを返事に入れる(最大3行)</span>
        <input
          type="checkbox"
          checked={s.notes}
          disabled={busy}
          onChange={(e) => void patch({ notes: e.target.checked })}
        />
      </label>
      <label className="settings__row">
        <span>学習データの候補を貯める</span>
        <input
          type="checkbox"
          checked={s.lora}
          disabled={busy}
          onChange={(e) => void patch({ lora: e.target.checked })}
        />
      </label>
      <label className="settings__field">
        <span>学習データの書き出し先(空なら {s.export_dir_default})</span>
        <input
          className="settings__input"
          value={dir}
          disabled={busy}
          placeholder={s.export_dir_default}
          onChange={(e) => setDir(e.target.value)}
          onBlur={() => dir !== s.export_dir && void patch({ export_dir: dir })}
        />
      </label>
      <p className="settings__note">{statusLine(info.status, s.enabled)}</p>
      {last && (
        <p className="settings__note">
          前回: {last.day}({runStatusText(last.status)})・{runSummary(last)}
        </p>
      )}
      <div className="settings__buttons">
        <button
          className="settings__btn"
          disabled={busy || info.status.running}
          onClick={() => void startNow()}
        >
          今すぐ振り返る
        </button>
      </div>
      {message && <p className="settings__note">{message}</p>}
      {error && <p className="settings__error">{error}</p>}
    </section>
  );
}
