/**
 * 「PC の外にも置く」(ADR 0132)。バックアップを暗号化した1ファイルを、週1回ほかの場所へ置く。
 * 置き場所と合言葉がそろうまで、オンにできない。
 */
import { useState } from "react";
import { localTime } from "../memory/memoryApi";
import { Hint, ToggleRow } from "../settings/ui";
import { passphraseProblem, placeWarning, sizeText, type OffsiteInfo } from "./backup";
import { FolderPick } from "./FolderPick";

export function OffsiteField(props: {
  offsite: OffsiteInfo;
  busy: boolean;
  /** コアへの頼み(終わったら様子を読み直す)。うまくいったら true */
  act: (path: string, method: string, body?: unknown) => Promise<boolean>;
}) {
  const { offsite, busy, act } = props;
  const patch = (body: Record<string, unknown>) => void act("/backup/settings", "PATCH", body);
  const ready = !!offsite.dir && offsite.has_passphrase;
  return (
    <div className="settings__field">
      <Hint summary="PC の外にも置く(暗号化)">
        火事や盗難で PC ごと失ったときのための写しです。バックアップを1つのファイルに暗号化し、
        週に1回、OneDrive のフォルダや USB メモリなどへ置き直します。
        合言葉が無いと、誰にも開けません。
      </Hint>
      {offsite.dir && <code className="settings__path">{offsite.dir}</code>}
      {offsite.warnings.map((w) => (
        <small key={w} className="settings__error">
          {placeWarning(w)}
        </small>
      ))}
      <div className="settings__buttons">
        <FolderPick
          text={offsite.dir ? "外の置き場所を変える…" : "外の置き場所を選ぶ…"}
          label="外の置き場所"
          busy={busy}
          onPick={(offsite_dir) => patch({ offsite_dir })}
        />
      </div>
      {offsite.dir && (
        <PassphraseField
          saved={offsite.has_passphrase}
          busy={busy}
          onSave={(passphrase) => act("/backup/passphrase", "POST", { passphrase })}
        />
      )}
      {ready && (
        <>
          <ToggleRow
            label="週に1回、外にも置く"
            checked={offsite.on}
            disabled={busy}
            onChange={(on) => patch({ offsite: on })}
          />
          <div className="settings__buttons">
            <button
              className="settings__btn"
              disabled={busy}
              onClick={() => void act("/backup/offsite", "POST")}
            >
              {busy ? "お待ちください…" : "今すぐ外にも置く"}
            </button>
          </div>
        </>
      )}
      {offsite.last && (
        <p className={offsite.last.error ? "settings__error" : "settings__note"}>
          前回: {localTime(offsite.last.at)}・
          {offsite.last.error
            ? `置けませんでした: ${offsite.last.error}`
            : `置けました(${sizeText(offsite.last.size ?? 0)})`}
        </p>
      )}
    </div>
  );
}

/** 合言葉。打ち間違えたまま暗号化すると二度と開けないので、2回打ってもらう */
function PassphraseField(props: {
  saved: boolean;
  busy: boolean;
  onSave: (passphrase: string) => Promise<boolean>;
}) {
  const { saved, busy, onSave } = props;
  const [first, setFirst] = useState("");
  const [second, setSecond] = useState("");
  const problem = passphraseProblem(first, second);
  const save = async () => {
    if (!(await onSave(first))) return; // 失敗したら、打ち直さなくて済むように残す
    setFirst("");
    setSecond("");
  };
  return (
    <details className="settings__note" open={!saved}>
      <summary>合言葉{saved ? "(保存済み)を変える" : "を決める"}</summary>
      <p>
        紙などにも控えてください。なくすと、外に置いたファイルは二度と開けません。
        {saved && "変えると、次に取るときに新しい合言葉で置き直します。"}
        Windows の資格情報マネージャーに保存し、画面には出しません。
      </p>
      <input
        className="settings__input"
        type="password"
        autoComplete="new-password"
        aria-label="合言葉"
        placeholder="合言葉(12文字以上)"
        value={first}
        onChange={(e) => setFirst(e.target.value)}
      />
      <input
        className="settings__input"
        type="password"
        autoComplete="new-password"
        aria-label="合言葉をもう一度"
        placeholder="もう一度"
        value={second}
        onChange={(e) => setSecond(e.target.value)}
      />
      {first && second && problem && <p className="settings__error">{problem}</p>}
      <div className="settings__buttons">
        <button className="settings__btn" disabled={busy || !!problem} onClick={() => void save()}>
          合言葉を保存
        </button>
      </div>
    </details>
  );
}
