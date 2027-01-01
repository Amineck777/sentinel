import { useState } from "react";
import { pickFolder } from "../settings/pickFolder";
import { isTauri } from "../settings/shellSettings";

/** フォルダを選ぶボタン。ブラウザ開発では選ぶ画面が無いので、パスを打つ欄にする */
export function FolderPick(props: {
  text: string;
  label: string;
  busy: boolean;
  onPick: (path: string) => void;
}) {
  const { text, label, busy, onPick } = props;
  const [typed, setTyped] = useState("");
  if (isTauri()) {
    return (
      <button
        className="settings__btn"
        disabled={busy}
        onClick={() => void pickFolder().then((p) => p && onPick(p))}
      >
        {text}
      </button>
    );
  }
  return (
    <input
      className="settings__input"
      value={typed}
      disabled={busy}
      placeholder={`${label}のパス`}
      aria-label={label}
      onChange={(e) => setTyped(e.target.value)}
      onBlur={() => {
        if (typed) onPick(typed);
        setTyped("");
      }}
    />
  );
}
