/**
 * Ctrl+/(または F1)で出すキー一覧(ADR 0126 PR4)。チャット窓の上に重ねて出す。
 * - どこでも効くキー: シェルに実際に登録できたキー(代わりのキーならそれ)を出す
 * - チャット窓・アバター窓・記憶の窓のキー: keymap.ts の表をそのまま出す(表と動きが同じものを読む)
 * Esc か Ctrl+/ もう一度で閉じる(閉じるのはチャット窓のキーの処理が受け持つ)。
 */
import { useEffect, useState } from "react";
import { getHotkeys, HOTKEY_ACTIONS, type HotkeyStatus } from "../settings/hotkeys";
import { isTauri } from "../settings/shellSettings";
import { keysFor } from "./keymap";
import "./keys.css";

export function KeyHelp(props: { onClose: () => void; onChangeKeys: () => void }) {
  const { onClose, onChangeKeys } = props;
  const [global, setGlobal] = useState<HotkeyStatus[] | null>(null);
  useEffect(() => {
    if (isTauri()) void getHotkeys().then(setGlobal, () => setGlobal(null));
  }, []);

  return (
    <div className="keyhelp-backdrop" onMouseDown={onClose}>
      <div
        className="keyhelp"
        role="dialog"
        aria-label="キー一覧"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <header className="keyhelp__head">
          <h1>キー一覧</h1>
          <button className="keyhelp__close" onClick={onClose} aria-label="閉じる">
            ×
          </button>
        </header>

        <div className="keyhelp__body">
          <section>
            <h2>どこでも(ほかのアプリを使っているときも)</h2>
            <table className="keyhelp__table">
              <tbody>
                {HOTKEY_ACTIONS.map(({ action, label }) => {
                  const st = global?.find((g) => g.action === action);
                  return (
                    <tr key={action}>
                      <td>
                        {!isTauri() ? (
                          <span className="keyhelp__dim">デスクトップアプリのみ</span>
                        ) : st?.active ? (
                          <kbd>{st.active}</kbd>
                        ) : (
                          <span className="keyhelp__dim">
                            {st?.state === "off" ? "オフ" : "未登録"}
                          </span>
                        )}
                      </td>
                      <td>{label}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </section>

          <KeyTable title="この窓(チャット)" scope="chat" />
          <KeyTable title="アバターの窓(アバターをクリックしてから)" scope="avatar" />
          <KeyTable title="記憶の窓" scope="memory" />
        </div>

        <footer className="keyhelp__foot">
          <button className="keyhelp__btn" onClick={onChangeKeys}>
            キーを変える…
          </button>
          <span className="keyhelp__dim">変えられるのは「どこでも」のキーです</span>
        </footer>
      </div>
    </div>
  );
}

function KeyTable(props: { title: string; scope: "chat" | "avatar" | "memory" }) {
  return (
    <section>
      <h2>{props.title}</h2>
      <table className="keyhelp__table">
        <tbody>
          {keysFor(props.scope)
            // どの窓でも効くキー(Ctrl+/・Ctrl+,)はチャットの表にだけ出す(同じものを2回出さない)
            .filter((k) => props.scope === "chat" || k.scope !== "all")
            .map((k) => (
              <tr key={k.action}>
                <td>
                  <kbd>{k.keys}</kbd>
                </td>
                <td>{k.label}</td>
              </tr>
            ))}
        </tbody>
      </table>
    </section>
  );
}
