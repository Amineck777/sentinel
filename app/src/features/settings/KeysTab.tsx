/**
 * 歯車の「キー操作と窓」タブ(ADR 0126)。
 * PR1 では、今あるキー(チャット・声で話す)の表示と、チャット窓の置き方だけを集める。
 * キーを押して変える欄は PR3、窓の中のキーの一覧は PR4 でここに足す。
 */
import { useEffect, useState } from "react";
import { getHotkey, getVoiceHotkey, isTauri, type ShellSettings } from "./shellSettings";
import { Hint, ToggleRow } from "./ui";

/** 登録できたキー。undefined = 問い合わせ中、null = 登録できなかった */
type KeyState = string | null | undefined;

export function KeysTab(props: {
  settings: ShellSettings | null;
  change: (patch: Partial<ShellSettings>) => Promise<void>;
}) {
  const { settings, change } = props;
  const [chatKey, setChatKey] = useState<KeyState>(undefined);
  const [voiceKey, setVoiceKey] = useState<KeyState>(undefined);
  useEffect(() => {
    if (!isTauri()) return;
    void getHotkey().then(setChatKey, () => setChatKey(null));
    void getVoiceHotkey().then(setVoiceKey, () => setVoiceKey(null));
  }, []);

  return (
    <>
      <section>
        <h2>どこでも効くキー</h2>
        {!isTauri() ? (
          <p className="settings__note">デスクトップアプリでのみ使えます。</p>
        ) : (
          <dl className="settings__keys">
            <dt>チャットを出し入れ</dt>
            <dd>
              <KeyLabel value={chatKey} />
            </dd>
            <dt>声で話す</dt>
            <dd>
              <KeyLabel value={voiceKey} />
            </dd>
          </dl>
        )}
        <Hint summary="他のアプリが使っているキーは、代わりの候補を自動で使います。">
          チャットは Alt+Space → Ctrl+Shift+Space → Ctrl+Alt+Space、声は Alt+Q → Ctrl+Alt+Q →
          Ctrl+Shift+Q の順に試します。今は環境変数 SENTINEL_HOTKEY・SENTINEL_VOICE_HOTKEY
          で変えられます(この画面で変えられるようにする予定です)。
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

/** キーの表示。登録できなかったときは理由が分かる言葉にする */
function KeyLabel(props: { value: KeyState }) {
  if (props.value === undefined) return <span className="settings__note">…</span>;
  if (props.value === null) return <span className="settings__warn">登録できませんでした</span>;
  return <kbd>{props.value}</kbd>;
}
