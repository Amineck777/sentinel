/**
 * チャット窓の1行の知らせ。「何日もバックアップが取れていない」「記憶を戻した・戻せなかった」。
 * ふだんは何も出さない。バックアップは黙って動くものなので、困ったときだけ知らせる。
 */
import { useEffect, useState } from "react";
import { api, type CoreInfo } from "../../api/client";
import { backupNotice, type BackupInfo } from "./backup";

/** 見に行く間隔。何日も取れていないことを知らせるだけなので、まれでよい */
const POLL_MS = 30 * 60 * 1000;
/** 戻した結果を閉じたことを覚えておく場所(この窓の localStorage) */
const SEEN_KEY = "sentinel.backup.seen";

/** `refresh` が変わったら見に行き直す(歯車を閉じたとき。直したのに知らせが残らないように) */
export function BackupNotice(props: { core: CoreInfo | null; refresh: unknown }) {
  const { core, refresh } = props;
  const [info, setInfo] = useState<BackupInfo | null>(null);
  const [seen, setSeen] = useState(() => localStorage.getItem(SEEN_KEY));
  const [closed, setClosed] = useState<string | null>(null);

  useEffect(() => {
    if (!core) return;
    let alive = true;
    const load = () =>
      api<BackupInfo>(core, "/backup").then(
        (got) => alive && setInfo(got),
        () => {}, // 読めないだけなら黙っておく(つながらないことは別の場所に出る)
      );
    void load();
    const id = window.setInterval(() => void load(), POLL_MS);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [core, refresh]);

  const notice = info && backupNotice(info, seen);
  if (!notice || notice.key === closed) return null;
  const close = () => {
    setClosed(notice.key);
    if (notice.key.startsWith("restore:")) {
      localStorage.setItem(SEEN_KEY, notice.key);
      setSeen(notice.key);
    }
  };
  return (
    <div className={`backup-notice${notice.error ? " backup-notice--error" : ""}`} role="status">
      <span>{notice.text}</span>
      <button onClick={close} aria-label="知らせを閉じる">
        ×
      </button>
    </div>
  );
}
