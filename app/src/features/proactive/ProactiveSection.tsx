/**
 * 設定画面の「声かけ」(エヴァから話しかける機能。ADR 0124 PR5)。
 * 毎日触るもの(オン・オフ、量、静かな時間帯、全画面で黙る、きっかけ、「あとで」の長さ)と、
 * 待っているリマインダーの一覧、「声かけを試す」をここに置く。
 * 間隔の分数などの調整値は config.yaml の proactive:(MAINTENANCE.md「声かけ」。決まり M5)。
 */
import { useCallback, useEffect, useState } from "react";
import { api, errText, resolveCore } from "../../api/client";
import {
  reasonText,
  shortTime,
  SNOOZE_CHOICES,
  TRIGGERS,
  TRY_CHOICES,
  VOLUMES,
  type ProactiveSettings,
  type ProactiveStatus,
  type Reminder,
  type TriggerKind,
} from "./proactive";

async function fetchAll(): Promise<{ status: ProactiveStatus; reminders: Reminder[] }> {
  const core = await resolveCore();
  const status = await api<ProactiveStatus>(core, "/proactive");
  const { reminders } = await api<{ reminders: Reminder[] }>(core, "/proactive/reminders");
  return { status, reminders };
}

export function ProactiveSection() {
  const [status, setStatus] = useState<ProactiveStatus | null>(null);
  const [reminders, setReminders] = useState<Reminder[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tryKind, setTryKind] = useState(TRY_CHOICES[0].value);

  /** 様子とリマインダーを読み直す */
  const load = useCallback(async () => {
    try {
      const got = await fetchAll();
      setStatus(got.status);
      setReminders(got.reminders);
    } catch (e) {
      setError(`読み込めませんでした: ${errText(e)}`);
    }
  }, []);
  useEffect(() => {
    // 開いたときに1回読む(ToolsSection と同じく、読み終わってから state に入れる)
    let alive = true;
    void fetchAll()
      .then((got) => {
        if (!alive) return;
        setStatus(got.status);
        setReminders(got.reminders);
      })
      .catch((e: unknown) => alive && setError(`読み込めませんでした: ${errText(e)}`));
    return () => {
      alive = false;
    };
  }, []);

  /** 何かをコアへ送って、終わったら様子を読み直す */
  const run = async (what: string, fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
      await load();
    } catch (e) {
      setError(`${what}できませんでした: ${errText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const patch = (body: Partial<ProactiveSettings>) =>
    run("変更", async () => {
      const core = await resolveCore();
      await api(core, "/proactive/settings", { method: "PATCH", body: JSON.stringify(body) });
    });

  const post = (path: string, body: unknown, what: string) =>
    run(what, async () => {
      const core = await resolveCore();
      await api(core, path, { method: "POST", body: JSON.stringify(body) });
    });

  const cancelReminder = (id: string) =>
    run("取り消し", async () => {
      const core = await resolveCore();
      await api(core, `/proactive/reminders/${id}`, { method: "DELETE" });
    });

  if (!status) {
    return (
      <section>
        <h2>声かけ</h2>
        <p className="settings__note">{error ?? "読み込み中…"}</p>
      </section>
    );
  }
  const s = status.settings;
  const toggleTrigger = (kind: TriggerKind, on: boolean) =>
    void patch({ triggers: { ...s.triggers, [kind]: on } });

  return (
    <section>
      <h2>声かけ</h2>
      <label className="settings__row">
        <span>自分から話しかける</span>
        <input
          type="checkbox"
          checked={s.enabled}
          disabled={busy}
          onChange={(e) => void patch({ enabled: e.target.checked })}
        />
      </label>

      <label className="settings__field">
        <span>量</span>
        <select
          className="settings__select"
          value={s.volume}
          disabled={busy || !s.enabled}
          onChange={(e) => void patch({ volume: e.target.value as ProactiveSettings["volume"] })}
        >
          {VOLUMES.map((v) => (
            <option key={v.value} value={v.value}>
              {v.label}
            </option>
          ))}
        </select>
      </label>

      <div className="settings__field">
        <span>静かな時間帯(リマインダーだけ鳴ります)</span>
        <div className="settings__buttons">
          <input
            className="settings__input"
            type="time"
            aria-label="静かな時間帯の始まり"
            value={s.quiet_start}
            disabled={busy}
            onChange={(e) => e.target.value && void patch({ quiet_start: e.target.value })}
          />
          <span>〜</span>
          <input
            className="settings__input"
            type="time"
            aria-label="静かな時間帯の終わり"
            value={s.quiet_end}
            disabled={busy}
            onChange={(e) => e.target.value && void patch({ quiet_end: e.target.value })}
          />
        </div>
      </div>

      <label className="settings__row">
        <span>全画面のアプリ(ゲーム・動画)のときは黙る</span>
        <input
          type="checkbox"
          checked={s.fullscreen_quiet}
          disabled={busy}
          onChange={(e) => void patch({ fullscreen_quiet: e.target.checked })}
        />
      </label>

      <label className="settings__field">
        <span>「あとで」と言ったら黙る長さ</span>
        <select
          className="settings__select"
          value={s.snooze_minutes}
          disabled={busy}
          onChange={(e) => void patch({ snooze_minutes: Number(e.target.value) })}
        >
          {SNOOZE_CHOICES.map((m) => (
            <option key={m} value={m}>
              {m < 60 ? `${m}分` : `${m / 60}時間`}
            </option>
          ))}
        </select>
      </label>

      <h3 className="settings__sub">きっかけ</h3>
      {TRIGGERS.map((t) => (
        <label key={t.kind} className="settings__row">
          <span>{t.label}</span>
          <input
            type="checkbox"
            checked={s.triggers[t.kind]}
            disabled={busy}
            onChange={(e) => toggleTrigger(t.kind, e.target.checked)}
          />
        </label>
      ))}

      <h3 className="settings__sub">いまの様子</h3>
      <p className="settings__note">
        {reasonText(status.reason)}。今日の声かけ {status.today_count}
        {status.daily_max !== undefined ? ` / ${status.daily_max}` : ""} 回
        {status.next_allowed_at ? `、次は ${shortTime(status.next_allowed_at)} 以降` : ""}
      </p>
      {status.snoozed_until && new Date(status.snoozed_until) > new Date() && (
        <div className="settings__buttons">
          <span className="settings__note">{shortTime(status.snoozed_until)} まで黙っています</span>
          <button
            className="settings__btn"
            disabled={busy}
            onClick={() => void post("/proactive/resume", {}, "再開")}
          >
            再開する
          </button>
        </div>
      )}

      <h3 className="settings__sub">リマインダー</h3>
      {reminders.length === 0 ? (
        <p className="settings__note">
          待っているものはありません。会話で「明日7時に起こして」のように頼めます。
        </p>
      ) : (
        <ul className="settings__list">
          {reminders.map((r) => (
            <li key={r.id} className="settings__row">
              <span>
                {shortTime(r.due_at)} {r.label || "(名前なし)"}
              </span>
              <button
                className="settings__btn"
                disabled={busy}
                onClick={() => void cancelReminder(r.id)}
              >
                消す
              </button>
            </li>
          ))}
        </ul>
      )}

      <h3 className="settings__sub">声かけを試す</h3>
      <div className="settings__buttons">
        <select
          className="settings__select"
          value={tryKind}
          disabled={busy}
          onChange={(e) => setTryKind(e.target.value)}
        >
          {TRY_CHOICES.map((c) => (
            <option key={c.value} value={c.value}>
              {c.label}
            </option>
          ))}
        </select>
        <button
          className="settings__btn"
          disabled={busy}
          onClick={() => void post("/proactive/try", { trigger: tryKind }, "声かけ")}
        >
          試す
        </button>
      </div>
      {error && <p className="settings__note">{error}</p>}
    </section>
  );
}
