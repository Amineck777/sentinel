/**
 * 歯車の「キー操作と窓」タブ(ADR 0126)。
 * PR2 で、どこでも効くキー3つ(チャット・声・アバター)の様子を出すようにした。
 * キーを押して変える欄は PR3、窓の中のキーの一覧は PR4 でここに足す。
 */
import { useEffect, useState } from "react";
import { getHotkeys, HOTKEY_ACTIONS, hotkeyNote, type HotkeyStatus } from "./hotkeys";
import { isTauri, type ShellSettings } from "./shellSettings";
import { Hint, ToggleRow } from "./ui";

export function KeysTab(props: {
  settings: ShellSettings | null;
  change: (patch: Partial<ShellSettings>) => Promise<void>;
}) {
  const { settings, change } = props;
  // undefined = 問い合わせ中、null = シェルに聞けなかった
  const [keys, setKeys] = useState<HotkeyStatus[] | null | undefined>(undefined);
  useEffect(() => {
    if (!isTauri()) return;
    void getHotkeys().then(setKeys, () => setKeys(null));
  }, []);

  return (
    <>
      <section>
        <h2>どこでも効くキー</h2>
        {!isTauri() ? (
          <p className="settings__note">デスクトップアプリでのみ使えます。</p>
        ) : (
          <dl className="settings__keys">
            {HOTKEY_ACTIONS.map(({ action, label }) => {
              const st = keys?.find((k) => k.action === action);
              const note = hotkeyNote(st);
              return (
                <div key={action} className="settings__keys-row">
                  <dt>
                    {label}
                    {note && <small className="settings__keys-note">{note}</small>}
                  </dt>
                  <dd>
                    <KeyLabel loading={keys === undefined} status={st} />
                  </dd>
                </div>
              );
            })}
          </dl>
        )}
        <Hint summary="他のアプリが使っているキーは、代わりの候補を自動で使います。">
          チャットは Alt+Space → Ctrl+Shift+Space → Ctrl+Alt+Space、声は Alt+Q → Ctrl+Alt+Q →
          Ctrl+Shift+Q、アバターは Alt+Shift+Space → Ctrl+Alt+A の順に試します。
          この画面でキーを変えられるようにする予定です。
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
