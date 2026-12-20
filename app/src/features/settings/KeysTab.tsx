/**
 * 歯車の「キー操作と窓」タブ(ADR 0126)。
 * - PR2: どこでも効くキー3つ(チャット・声・アバター)の様子を出す
 * - PR3: 「変える」を押してからキーを押すと、そのキーに変える。オフ・既定に戻すも選べる
 * 窓の中のキーの一覧は PR4 でここに足す。
 *
 * キーの登録はシェル(hotkeys.rs の set_hotkey)が行い、登録できなければ元のキーに戻して理由を返す。
 * 画面は押されたキーを「Ctrl+Alt+Q」の形にして渡すだけ(keyFromPress)。
 */
import { useEffect, useState } from "react";
import shellDefaults from "./shellDefaults.json";
import {
  getHotkeys,
  HOTKEY_ACTIONS,
  hotkeyNote,
  keyFromPress,
  setHotkey,
  type HotkeyAction,
  type HotkeyStatus,
} from "./hotkeys";
import { isTauri, type ShellSettings } from "./shellSettings";
import { Hint, ToggleRow } from "./ui";

/** 既定のキー(settings.rs の HotkeySettings が正。shellDefaults.json はその写し) */
const DEFAULT_KEYS: Record<HotkeyAction, string> = shellDefaults.hotkeys;

export function KeysTab(props: {
  settings: ShellSettings | null;
  change: (patch: Partial<ShellSettings>) => Promise<void>;
}) {
  const { settings, change } = props;
  // undefined = 問い合わせ中、null = シェルに聞けなかった
  const [keys, setKeys] = useState<HotkeyStatus[] | null | undefined>(undefined);
  /** いまキーを押して決めている動き(無ければ null) */
  const [capturing, setCapturing] = useState<HotkeyAction | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ action: HotkeyAction; text: string } | null>(null);

  useEffect(() => {
    if (!isTauri()) return;
    void getHotkeys().then(setKeys, () => setKeys(null));
  }, []);

  /** シェルにキーを変えてもらい、結果を表に反映する。失敗したら理由をその行に出す */
  const apply = async (action: HotkeyAction, key: string) => {
    setBusy(true);
    setMessage(null);
    try {
      const st = await setHotkey(action, key);
      setKeys((prev) => (prev ?? []).filter((k) => k.action !== action).concat(st));
    } catch (e) {
      setMessage({ action, text: String(e) });
    } finally {
      setBusy(false);
    }
  };

  // 「変える」を押したあと、次に押したキーを読む。
  // 窓全体で先に受け取り、ほかの処理(歯車を Esc で閉じる など)へは流さない
  useEffect(() => {
    if (!capturing) return;
    const onKey = (e: KeyboardEvent) => {
      e.preventDefault();
      e.stopPropagation();
      if (e.repeat) return;
      const r = keyFromPress(e);
      if (r.kind === "wait") return; // 修飾キーだけ。続きを待つ
      setCapturing(null);
      if (r.kind === "cancel") return;
      void apply(capturing, r.text);
    };
    window.addEventListener("keydown", onKey, { capture: true });
    return () => window.removeEventListener("keydown", onKey, { capture: true });
    // apply は毎回作り直されるが、読むのは capturing だけなので依存に入れない
  }, [capturing]);

  return (
    <>
      <section>
        <h2>どこでも効くキー</h2>
        {!isTauri() ? (
          <p className="settings__note">デスクトップアプリでのみ使えます。</p>
        ) : (
          <div className="settings__keys">
            {HOTKEY_ACTIONS.map(({ action, label }) => {
              const st = keys?.find((k) => k.action === action);
              const note = hotkeyNote(st);
              const isDefault = (st?.configured ?? DEFAULT_KEYS[action]) === DEFAULT_KEYS[action];
              const err = message?.action === action ? message.text : null;
              return (
                <div key={action} className="settings__keys-item">
                  <div className="settings__keys-row">
                    <div className="settings__keys-name">
                      {label}
                      {note && <small className="settings__keys-note">{note}</small>}
                    </div>
                    <div className="settings__keys-key">
                      {capturing === action ? (
                        <span className="settings__keys-capture" role="status">
                          キーを押してください(Esc でやめる)
                        </span>
                      ) : (
                        <KeyLabel loading={keys === undefined} status={st} />
                      )}
                    </div>
                  </div>
                  <div className="settings__buttons settings__keys-buttons">
                    <button
                      className="settings__btn"
                      disabled={busy || keys === null}
                      onClick={() => {
                        setMessage(null);
                        setCapturing(capturing === action ? null : action);
                      }}
                    >
                      {capturing === action ? "やめる" : "変える"}
                    </button>
                    {st?.state !== "off" && (
                      <button
                        className="settings__btn"
                        disabled={busy || capturing !== null || keys === null}
                        onClick={() => void apply(action, "")}
                      >
                        オフ
                      </button>
                    )}
                    {(!isDefault || st?.state === "off") && (
                      <button
                        className="settings__btn"
                        disabled={busy || capturing !== null || keys === null}
                        onClick={() => void apply(action, DEFAULT_KEYS[action])}
                      >
                        既定({DEFAULT_KEYS[action]})に戻す
                      </button>
                    )}
                  </div>
                  {err && <p className="settings__error">{err}</p>}
                </div>
              );
            })}
          </div>
        )}
        <Hint summary="Alt・Ctrl・Win のどれかと一緒に押すキーにしてください。">
          Ctrl+Space(日本語入力の切替)や Alt+F4・Alt+Tab のように Windows が使うキーは選べません。
          ほかのアプリが使っているキーは登録できず、元のキーのままになります。
          起動したときに登録できなかったキーは、代わりの候補(チャットは Ctrl+Shift+Space →
          Ctrl+Alt+Space、声は Ctrl+Alt+Q → Ctrl+Shift+Q、アバターは Ctrl+Alt+A)を自動で使います。
        </Hint>
      </section>

      {settings && (
        <section>
          <h2>チャット窓</h2>
          <ToggleRow
            label="チャットをアバターの横に出す"
            checked={settings.chatBesideAvatar}
            onChange={(on) => void change({ chatBesideAvatar: on })}
          />
          <ToggleRow
            label="アバターとチャットを一緒に動かす"
            checked={settings.windowsMoveTogether}
            onChange={(on) => void change({ windowsMoveTogether: on })}
          />
        </section>
      )}
    </>
  );
}

/** キーの表示。登録できなかった・オフのときは言葉で出す */
function KeyLabel(props: { loading: boolean; status: HotkeyStatus | undefined }) {
  const { loading, status } = props;
  if (loading) return <span className="settings__note">…</span>;
  if (!status || status.state === "failed")
    return <span className="settings__warn">登録できません</span>;
  if (status.state === "off" || !status.active) return <span className="settings__note">オフ</span>;
  return <kbd>{status.active}</kbd>;
}
