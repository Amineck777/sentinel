/**
 * 設定画面の「気持ち」欄(疑似感情 PR6、ADR 0118 §8)。
 * 今のキャラの気持ちを初期状態に戻す(信頼・親しさは初期値、今ある気持ちと長期の揺らぎは無しに)。
 * 履歴は消さない(記憶の窓の「様子」→「気持ち」に「初期化」として残る)。
 *
 * 取り返しがつかないので、押すと確かめる欄が出て、もう一度押したときだけ戻す。
 * (ブラウザの confirm() は使わない。Tauri の窓で止まることがあるため)
 */
import { useState } from "react";
import { api, errText, resolveCore } from "../../api/client";
import { Hint } from "./ui";

type ResetDone = { feelings: number; pulses: number; relationship_events: number };

export function AffectResetSection(props: { characterName: string }) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reset = async () => {
    setBusy(true);
    setError(null);
    try {
      const core = await resolveCore();
      const done = await api<ResetDone>(core, "/affect/reset", {
        method: "POST",
        body: JSON.stringify({ confirm: "reset" }),
      });
      setResult(
        `初期状態に戻しました(気持ち ${done.feelings} 件・関係の変化 ${done.relationship_events} 件を記録に残しました)`,
      );
      setAsking(false);
    } catch (e) {
      // 汎用モード(キャラなし)だと 409、キャラの Pack が無いと 404。どちらもコアの説明が文になる
      setError(`戻せませんでした: ${errText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section>
      <h2>気持ち</h2>
      <Hint
        summary={`${props.characterName || "キャラ"}の気持ち・信頼・親しさは、会話から少しずつ動きます。`}
      >
        中身は記憶の窓の「様子」→「気持ち」で見られ、間違った判定はそこで1件ずつ取り消せます。
      </Hint>
      {!asking ? (
        <button className="settings__btn" onClick={() => setAsking(true)}>
          気持ちを初期状態に戻す…
        </button>
      ) : (
        <div className="settings__confirm">
          <p>
            信頼・親しさを初期値に戻し、今ある気持ちと長期の揺らぎを無しにします。元には戻せません(履歴は残ります)。
          </p>
          <div className="settings__buttons">
            <button
              className="settings__btn settings__btn--danger"
              disabled={busy}
              onClick={() => void reset()}
            >
              初期状態に戻す
            </button>
            <button className="settings__btn" disabled={busy} onClick={() => setAsking(false)}>
              やめる
            </button>
          </div>
        </div>
      )}
      {result && <p className="settings__note">{result}</p>}
      {error && <p className="settings__error">{error}</p>}
    </section>
  );
}
