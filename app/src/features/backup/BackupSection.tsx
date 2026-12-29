/**
 * 歯車 → エヴァの行動 →「バックアップ」(ADR 0131)。
 * 置き場所・自動・一緒に守るフォルダ・今すぐ取る・一覧から戻す。
 * 戻すのは次の起動のとき(動いている最中の記憶は入れ替えられないため)。
 */
import { useCallback, useEffect, useState } from "react";
import { api, errText, resolveCore } from "../../api/client";
import { localTime } from "../memory/memoryApi";
import { pickFolder } from "../settings/pickFolder";
import { isTauri } from "../settings/shellSettings";
import { Hint, ToggleRow } from "../settings/ui";
import {
  backupSummary,
  countsText,
  placeWarning,
  sizeText,
  type BackupInfo,
  type BackupItem,
} from "./backup";

export function BackupSection() {
  const [info, setInfo] = useState<BackupInfo | null>(null);
  const [items, setItems] = useState<BackupItem[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  /** 「この日に戻す」の確認を出している回 */
  const [asking, setAsking] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    void resolveCore()
      .then((core) => api<BackupInfo>(core, "/backup"))
      .then((got) => alive && setInfo(got))
      .catch((e: unknown) => alive && setError(`読み込めませんでした: ${errText(e)}`));
    return () => {
      alive = false;
    };
  }, []);

  /** コアへの頼み1つ。終わったら(失敗しても)今の様子を読み直す */
  const act = useCallback(async (path: string, method: string, body?: unknown) => {
    setBusy(true);
    setError(null);
    try {
      const core = await resolveCore();
      try {
        await api(core, path, {
          method,
          body: body === undefined ? undefined : JSON.stringify(body),
        });
      } catch (e) {
        setError(errText(e));
      }
      setInfo(await api<BackupInfo>(core, "/backup"));
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
      setAsking(null);
    }
  }, []);

  const loadItems = useCallback(async () => {
    try {
      const core = await resolveCore();
      setItems((await api<{ items: BackupItem[] }>(core, "/backup/list")).items);
    } catch (e) {
      setError(`一覧を読めませんでした: ${errText(e)}`);
    }
  }, []);

  if (!info) {
    return (
      <section>
        <h2>バックアップ</h2>
        <p className="settings__note">{error ?? "読み込み中…"}</p>
      </section>
    );
  }

  const patch = (body: Record<string, unknown>) => act("/backup/settings", "PATCH", body);
  const setDir = async (dir: string) => {
    await patch({ dir });
    setItems(null); // 前の置き場所の一覧を見せ続けない
  };
  return (
    <section>
      <h2>バックアップ</h2>
      <Hint summary="記憶・人格・設定を、1日1回ほかの場所へ写します。">
        夜の振り返りのあとか、前に取ってから20時間たったときに取ります。
        取るたびに、読み直して壊れていないかを確かめます。
        直近7日分と、週ごとに4つ、月ごとに12個を残し、それより古い分は消します。
        どこにも送りません。中身は暗号化していないので、PC を使える人なら読めます。
      </Hint>

      {info.pending && (
        <div className="settings__confirm" role="status">
          <p>
            {info.pending.kind === "undo"
              ? "戻す前の記憶に戻す予約をしました。"
              : `${localTime(info.pending.taken)} の記憶に戻す予約をしました。`}
            アプリを閉じて開き直すと入れ替わります(開発用に起動しているときは、コアも閉じます)。
          </p>
          <div className="settings__buttons">
            <button
              className="settings__btn"
              disabled={busy}
              onClick={() => void act("/backup/restore", "DELETE")}
            >
              予約を取り消す
            </button>
          </div>
        </div>
      )}

      <PlaceField info={info} busy={busy} onChange={(dir) => void setDir(dir)} />

      {info.dir && (
        <>
          <ToggleRow
            label="1日1回、自動で取る"
            checked={info.auto}
            disabled={busy}
            onChange={(auto) => void patch({ auto })}
          />
          <ExtraDirs
            dirs={info.extra_dirs}
            busy={busy}
            onChange={(extra_dirs) => void patch({ extra_dirs })}
          />
          <div className="settings__buttons">
            <button
              className="settings__btn"
              disabled={busy}
              onClick={() => void act("/backup", "POST").then(() => items && loadItems())}
            >
              {busy ? "お待ちください…" : "今すぐ取る"}
            </button>
          </div>
          {info.last && (
            <p className={info.last.error ? "settings__error" : "settings__note"}>
              前回: {localTime(info.last.at)}・{backupSummary(info.last)}
            </p>
          )}
          {info.last?.warnings?.map((w) => (
            <p key={w} className="settings__error">
              {w}
            </p>
          ))}

          <details
            className="settings__note"
            onToggle={(e) => e.currentTarget.open && !items && void loadItems()}
          >
            <summary>前の日の記憶に戻す</summary>
            <p>今の記憶: {countsText(info.counts)}</p>
            {info.can_undo && (
              <div className="settings__buttons">
                <button
                  className="settings__btn"
                  disabled={busy || !!info.pending}
                  onClick={() => void act("/backup/restore", "POST", { undo: true })}
                >
                  戻す前に戻す
                </button>
              </div>
            )}
            {!items && <p>読み込み中…</p>}
            {items?.length === 0 && <p>まだ1つもありません。</p>}
            <ul className="backup-list">
              {items?.map((b) => (
                <li key={b.name}>
                  <div>
                    <strong>{localTime(b.taken)}</strong>
                    {!b.mine && <em> 別の記憶データ(前の PC など)</em>}
                    <br />
                    {b.error ?? `${b.counts ? countsText(b.counts) : ""}・${sizeText(b.size)}`}
                  </div>
                  {!b.error && asking !== b.name && (
                    <button
                      className="settings__btn"
                      disabled={busy || !!info.pending}
                      onClick={() => setAsking(b.name)}
                    >
                      この日に戻す
                    </button>
                  )}
                  {asking === b.name && (
                    <div className="settings__confirm">
                      <p>
                        これより後の会話と記憶は、エヴァから見えなくなります(人格と設定は変わりません)。
                        今の記憶は別に残すので、「戻す前に戻す」で取り消せます。
                      </p>
                      <div className="settings__buttons">
                        <button
                          className="settings__btn"
                          disabled={busy}
                          onClick={() => void act("/backup/restore", "POST", { name: b.name })}
                        >
                          次の起動で戻す
                        </button>
                        <button className="settings__btn" onClick={() => setAsking(null)}>
                          やめる
                        </button>
                      </div>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </details>
        </>
      )}
      {error && <p className="settings__error">{error}</p>}
    </section>
  );
}

/** 置き場所。初めは決まっていないので、おすすめの場所を確かめてもらってから始める */
function PlaceField(props: { info: BackupInfo; busy: boolean; onChange: (dir: string) => void }) {
  const { info, busy, onChange } = props;
  const [typed, setTyped] = useState("");
  return (
    <div className="settings__field">
      <span>置き場所</span>
      {info.dir ? (
        <code className="settings__path">{info.dir}</code>
      ) : (
        <p className="settings__note">まだ決めていません。決めるまでは自動でも取りません。</p>
      )}
      {info.warnings.map((w) => (
        <small key={w} className="settings__error">
          {placeWarning(w)}
        </small>
      ))}
      <div className="settings__buttons">
        {!info.dir && info.dir_suggested && (
          <button
            className="settings__btn"
            disabled={busy}
            onClick={() => onChange(info.dir_suggested!)}
          >
            {info.dir_suggested} に置く
          </button>
        )}
        {isTauri() ? (
          <button
            className="settings__btn"
            disabled={busy}
            onClick={() => void pickFolder().then((p) => p && onChange(p))}
          >
            フォルダを選ぶ…
          </button>
        ) : (
          // ブラウザ開発ではフォルダを選ぶ画面が無いので、パスを打つ
          <input
            className="settings__input"
            value={typed}
            disabled={busy}
            placeholder="フォルダのパス"
            aria-label="置き場所"
            onChange={(e) => setTyped(e.target.value)}
            onBlur={() => typed && onChange(typed)}
          />
        )}
      </div>
    </div>
  );
}

/** 一緒に守るフォルダ(人格の元データなど、Git に入れていないもの) */
function ExtraDirs(props: { dirs: string[]; busy: boolean; onChange: (dirs: string[]) => void }) {
  const { dirs, busy, onChange } = props;
  const [typed, setTyped] = useState("");
  const add = (p: string | null) => p && onChange([...dirs, p]);
  return (
    <div className="settings__field">
      <Hint summary="一緒に守るフォルダ">
        人格の元データ(persona_private)のように、作り直せないフォルダを足します。 1つ500 MB
        までで、超えたフォルダは入れずに知らせます。
      </Hint>
      <ul className="backup-list">
        {dirs.map((d) => (
          <li key={d}>
            <code className="settings__path">{d}</code>
            <button
              className="settings__btn"
              disabled={busy}
              aria-label={`${d} を外す`}
              onClick={() => onChange(dirs.filter((x) => x !== d))}
            >
              外す
            </button>
          </li>
        ))}
      </ul>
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
          <input
            className="settings__input"
            value={typed}
            disabled={busy}
            placeholder="足すフォルダのパス"
            aria-label="足すフォルダ"
            onChange={(e) => setTyped(e.target.value)}
            onBlur={() => {
              add(typed || null);
              setTyped("");
            }}
          />
        )}
      </div>
    </div>
  );
}
