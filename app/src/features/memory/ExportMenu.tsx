import { useEffect, useState } from "react";

import { errText, type CoreInfo } from "../../api/client";
import { call, post } from "./memoryApi";
import { exportSummary, exportWarning, type ExportInfo, type ExportResult } from "./memoryExport";
import { PopMenu } from "./PopMenu";

/**
 * 一覧の右上の「…」。いまは「Markdown に書き出す」だけ。
 * たまにしか使わないので、ボタンを並べずに板の中へしまっておく。
 */
export function ExportMenu(props: {
  core: CoreInfo;
  onResult: (text: string, error: boolean) => void;
}) {
  return (
    <PopMenu label="…" title="書き出し" className="mem-chip">
      <ExportPanel {...props} />
    </PopMenu>
  );
}

/** 板の中身。開いたときに読みに行く(書き出し先は歯車で変わるため、毎回読む) */
function ExportPanel(props: { core: CoreInfo; onResult: (text: string, error: boolean) => void }) {
  const { core, onResult } = props;
  const [info, setInfo] = useState<ExportInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    call<ExportInfo>(core, "/memory/export").then(
      (r) => alive && setInfo(r),
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core]);

  const start = async () => {
    setBusy(true);
    try {
      const r = await call<ExportResult>(core, "/memory/export", post());
      onResult(exportSummary(r), false);
    } catch (e) {
      onResult(`書き出せませんでした: ${errText(e)}`, true);
    } finally {
      setBusy(false);
    }
  };

  if (!info) return <p className="mem-export__note">{error ?? "読み込み中…"}</p>;
  return (
    <div className="mem-export">
      <button className="mem-chip" disabled={busy} onClick={() => void start()}>
        {busy ? "書き出しています…" : "Markdown に書き出す"}
      </button>
      {/* 個人的な中身なので、どこにファイルができるかを押す前に見せる */}
      <p className="mem-export__note">
        書き出し先: <code>{info.dir}</code>
      </p>
      {info.warnings.map((w) => (
        <p key={w} className="mem-export__note mem-export__note--warn">
          {exportWarning(w)}
        </p>
      ))}
      <p className="mem-export__note">場所は歯車の「記憶と知識」で変えられます</p>
    </div>
  );
}
