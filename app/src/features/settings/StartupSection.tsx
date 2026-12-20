/**
 * 歯車 →「〇〇の行動」の「起動」欄(ADR 0127)。起動時にエヴァを先に起こす(LLM と声の先読み)かどうか。
 * 値はコアが持つ(GET/PATCH /v1/system/startup/settings。kv に保存し、config の startup.warmup より優先)。
 * 起動画面を出すかどうかはシェルの設定なので、こちらではなく「見た目」タブに置く。
 */
import { useEffect, useState } from "react";
import { api, errText, resolveCore } from "../../api/client";
import { ToggleRow } from "./ui";

type StartupSettings = { warmup: boolean };

export function StartupSection(props: { characterName: string }) {
  const [settings, setSettings] = useState<StartupSettings | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    // 開いたときに1回読む(ほかの欄と同じく、読み終わってから state に入れる)
    let alive = true;
    void resolveCore()
      .then((core) => api<StartupSettings>(core, "/system/startup/settings"))
      .then((got) => alive && setSettings(got))
      .catch((e: unknown) => alive && setError(`読み込めませんでした: ${errText(e)}`));
    return () => {
      alive = false;
    };
  }, []);

  const change = async (warmup: boolean) => {
    setBusy(true);
    setError(null);
    try {
      const core = await resolveCore();
      const got = await api<StartupSettings>(core, "/system/startup/settings", {
        method: "PATCH",
        body: JSON.stringify({ warmup }),
      });
      setSettings(got);
    } catch (e) {
      setError(`変更できませんでした: ${errText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  // 汎用モードではキャラの名前が無いので「キャラ」と呼ぶ(タブの名前と同じ決まり)
  const name =
    props.characterName && props.characterName !== "汎用モード" ? props.characterName : "キャラ";
  return (
    <section>
      <h2>起動</h2>
      {settings ? (
        <ToggleRow
          label={`起動時に${name}を先に起こす`}
          checked={settings.warmup}
          disabled={busy}
          onChange={(on) => void change(on)}
          hint={
            <>
              起動画面を出している間に、LLM
              のモデルと人格、声のモデルを先に読み込みます。最初の返事が速くなります。 ゲーム中など
              GPU を空けておきたいときはオフにしてください(次の起動から効きます)。
            </>
          }
        />
      ) : (
        <p className="settings__note">{error ?? "読み込み中…"}</p>
      )}
      {settings && error && <p className="settings__error">{error}</p>}
    </section>
  );
}
