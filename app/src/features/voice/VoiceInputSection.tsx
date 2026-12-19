/**
 * 設定画面の「声で話す」(音声入力。ADR 0125 PR4)。
 * 毎日触るもの(オン・オフ、使うマイク、送る前に確かめる)と、マイクテスト、キーの案内をここに置く。
 * しきい値・黙ったら終わる長さなどの調整値は config.yaml の stt:(MAINTENANCE.md「声で話す」。決まり M5)。
 * キーの変更は「キー操作」の機能でまとめて作る(今は環境変数 SENTINEL_VOICE_HOTKEY)。
 */
import { useEffect, useState } from "react";
import { api, errText, resolveCore } from "../../api/client";
import { isTauri } from "../settings/shellSettings";
import { MicIcon } from "./MicIcon";
import {
  notifyVoiceSettingsChanged,
  onStt,
  useMicView,
  type SttStatus,
  type VoiceInputSettings,
} from "./voiceInput";

type Device = { id: number; name: string; default: boolean };

/** マイクテストの結果(歯車の中だけに出す) */
type TestResult = { text: string; ms?: number } | { error: string } | null;

async function getVoiceHotkey(): Promise<string | null> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<string | null>("get_voice_hotkey");
}

export function VoiceInputSection() {
  const [status, setStatus] = useState<SttStatus | null>(null);
  const [devices, setDevices] = useState<Device[]>([]);
  const [hotkey, setHotkey] = useState<string | null | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<TestResult>(null);
  const mic = useMicView();
  const testing = mic.test && mic.state !== "idle";

  // 開いたときに1回読む(状態・マイクの一覧・登録できたキー)
  useEffect(() => {
    let alive = true;
    void (async () => {
      try {
        const core = await resolveCore();
        const st = await api<SttStatus>(core, "/stt");
        const { devices: list } = await api<{ devices: Device[] }>(core, "/stt/devices");
        if (!alive) return;
        setStatus(st);
        setDevices(list);
      } catch (e) {
        if (alive) setError(`読み込めませんでした: ${errText(e)}`);
      }
    })();
    if (isTauri()) void getVoiceHotkey().then(setHotkey, () => setHotkey(null));
    return () => {
      alive = false;
    };
  }, []);

  // マイクテストの結果を受け取る(チャットへは送られない)
  useEffect(
    () =>
      onStt((e) => {
        if (!e.test) return;
        if (e.state === "text") setResult({ text: e.text ?? "", ms: e.stt_ms });
        else if (e.state === "empty") setResult({ text: "" });
        else if (e.state === "error") setResult({ error: e.message ?? "失敗しました" });
        else if (e.state === "idle" && e.reason === "no_speech")
          setResult({ error: "話し声が聞こえませんでした。マイクの音量を確かめてください" });
      }),
    [],
  );

  const patch = async (body: Partial<VoiceInputSettings>) => {
    setBusy(true);
    setError(null);
    try {
      const core = await resolveCore();
      const settings = await api<VoiceInputSettings>(core, "/stt/settings", {
        method: "PATCH",
        body: JSON.stringify(body),
      });
      setStatus((s) => (s ? { ...s, settings } : s));
      notifyVoiceSettingsChanged(); // 入力欄のマイクボタンを出し入れし直す
    } catch (e) {
      setError(`変更できませんでした: ${errText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  /** マイクテスト: 押して話す → 黙ると文字が出る。もう一度押すとその場で終える */
  const toggleTest = async () => {
    setError(null);
    try {
      const core = await resolveCore();
      if (testing) {
        await api(core, "/stt/listen/stop", { method: "POST" });
      } else {
        setResult(null);
        await api(core, "/stt/listen", {
          method: "POST",
          body: JSON.stringify({ mode: "toggle", send: false }),
        });
      }
    } catch (e) {
      setResult({ error: errText(e) });
    }
  };

  if (!status) {
    return (
      <section>
        <h2>声で話す</h2>
        <p className="settings__note">{error ?? "読み込み中…"}</p>
      </section>
    );
  }
  const s = status.settings;
  const ready = !!status.engine && status.installed;
  const micValue = s.mic_device === null ? "" : String(s.mic_device);

  return (
    <section>
      <h2>声で話す</h2>
      {!ready && (
        <p className="settings__note">
          {status.engine
            ? `音声認識のモデル(${status.model})がありません。scripts/setup_stt.py を実行してください。`
            : "音声入力はオフです(config.yaml の stt.engine)。"}
        </p>
      )}
      <label className="settings__row">
        <span>声で話しかける</span>
        <input
          type="checkbox"
          checked={s.enabled}
          disabled={busy}
          onChange={(e) => void patch({ enabled: e.target.checked })}
        />
      </label>
      <p className="settings__note">
        {hotkey ? (
          <kbd>{hotkey}</kbd>
        ) : hotkey === null ? (
          "(キーを登録できませんでした)"
        ) : (
          <kbd>Alt+Q</kbd>
        )}{" "}
        を長く押す = 押している間だけ聞いて、離したら送る。短く押す =
        黙ったら送る。入力欄のマイクのボタンと、アバターの右クリック「声で話す」でも話せます。
        キーの変更は今は環境変数 SENTINEL_VOICE_HOTKEY です。
      </p>

      <label className="settings__field">
        <span>マイク</span>
        <select
          className="settings__select"
          value={micValue}
          disabled={busy}
          onChange={(e) =>
            void patch({ mic_device: e.target.value === "" ? null : Number(e.target.value) })
          }
        >
          <option value="">Windows の既定のマイク</option>
          {/* 一覧に無い番号・名前(config.yaml で決めたもの)もそのまま見せる */}
          {micValue !== "" && !devices.some((d) => String(d.id) === micValue) && (
            <option value={micValue}>{micValue}</option>
          )}
          {devices.map((d) => (
            <option key={d.id} value={String(d.id)}>
              {d.name}
              {d.default ? "(既定)" : ""}
            </option>
          ))}
        </select>
      </label>

      <label className="settings__row">
        <span>送る前に確かめる(聞き取った文を入力欄に入れる)</span>
        <input
          type="checkbox"
          checked={s.confirm}
          disabled={busy}
          onChange={(e) => void patch({ confirm: e.target.checked })}
        />
      </label>

      <label className="settings__row">
        <span>会話モード(エヴァが言い終えたら続けて聞く)</span>
        <input
          type="checkbox"
          checked={s.conversation}
          disabled={busy}
          onChange={(e) => void patch({ conversation: e.target.checked })}
        />
      </label>
      <p className="settings__note">
        声で話しかけたときだけ、返事のあとにキーを押さずに続けて話せます。8秒話さなければ聞くのをやめます。
      </p>

      <h3 className="settings__sub">マイクテスト</h3>
      <div className="settings__buttons">
        <button
          className="settings__btn"
          disabled={!ready || (mic.state !== "idle" && !testing) || mic.state === "transcribing"}
          onClick={() => void toggleTest()}
        >
          <MicIcon /> {testing && mic.state === "listening" ? "止める" : "話してみる"}
        </button>
        {testing && (
          <span className="mic-status">
            {mic.state === "listening" ? (
              <span className="mic-status__bar" aria-label="音の大きさ">
                <span style={{ width: `${Math.round(mic.level * 100)}%` }} />
              </span>
            ) : (
              "文字にしています…"
            )}
          </span>
        )}
      </div>
      {result && (
        <p className="settings__note" role="status">
          {"error" in result
            ? `⚠ ${result.error}`
            : result.text
              ? `聞き取った文: 「${result.text}」${result.ms !== undefined ? `(${(result.ms / 1000).toFixed(1)}秒)` : ""}`
              : "うまく聞き取れませんでした。もう少し大きな声か、マイクの音量を上げてみてください。"}
        </p>
      )}
      <p className="settings__note">
        話しているのに音量バーがほとんど動かないときは、Windows の「設定 → システム → サウンド →
        入力」でマイクの音量を上げてください。テストの文はチャットへは送りません。声は保存しません。
      </p>
      {error && <p className="settings__error">{error}</p>}
    </section>
  );
}
