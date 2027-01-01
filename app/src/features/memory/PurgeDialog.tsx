import { useEffect, useState } from "react";
import { errText, type CoreInfo } from "../../api/client";
import type { BackupInfo } from "../backup/backup";
import { call, type ItemType, type PurgePreview } from "./memoryApi";

/**
 * 完全に削除の確認。何が消えるか(古い版・元の会話・同じ会話から作られたほかの記憶)を
 * 先に見せてから消す。取り消せないので、ここだけは知らせの「元に戻す」が出ない。
 * 消す記憶だけにつながっている人物・概念など(もの)も一緒に消える(コアの _orphans)。
 */
export function PurgeDialog(props: {
  core: CoreInfo;
  itemType: ItemType;
  itemId: string;
  onCancel: () => void;
  onDone: (text: string) => void;
}) {
  const { core, itemType, itemId } = props;
  const [withRelated, setWithRelated] = useState(false);
  const [preview, setPreview] = useState<PurgePreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  /** バックアップを使っているか(使っていなければ選択肢を出さない) */
  const [hasBackups, setHasBackups] = useState(false);
  const [oldBackups, setOldBackups] = useState(false);
  const path = `/memory/items/${itemType}/${itemId}`;

  useEffect(() => {
    let alive = true;
    call<PurgePreview>(core, `${path}/purge?with_related=${withRelated}`).then(
      (p) => alive && setPreview(p),
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, path, withRelated]);

  useEffect(() => {
    let alive = true;
    call<BackupInfo>(core, "/backup").then(
      (b) => alive && setHasBackups(!!b.last_ok),
      () => {}, // 読めなければ選択肢を出さないだけ(削除はできる)
    );
    return () => {
      alive = false;
    };
  }, [core]);

  const purge = async () => {
    setBusy(true);
    try {
      const r = await call<{
        deleted: { items: number; messages: number };
        backups: { removed?: number; error?: string; offsite_error?: string } | null;
      }>(core, `${path}?confirm=yes&with_related=${withRelated}&old_backups=${oldBackups}`, {
        method: "DELETE",
      });
      props.onDone(
        `完全に削除しました(記憶 ${r.deleted.items}件、会話の発言 ${r.deleted.messages}件)` +
          (r.backups?.error
            ? `。古いバックアップは消せませんでした: ${r.backups.error}`
            : r.backups
              ? `。古いバックアップと写しも${r.backups.removed ?? 0}個消しました` +
                // 手元の分だけ消えて、USB メモリなど外の分が残ったとき
                (r.backups.offsite_error
                  ? `。PC の外のコピーには残っています: ${r.backups.offsite_error}`
                  : "")
              : ""),
      );
    } catch (e) {
      setError(errText(e));
      setBusy(false);
    }
  };

  return (
    <div className="mem-modal" role="dialog" aria-modal="true" aria-labelledby="purge-title">
      <div className="mem-modal__box">
        <h1 id="purge-title">完全に削除しますか?</h1>
        {itemType === "entity" ? (
          <p>
            <strong>取り消せません。</strong>
            この点と、つながっている線が消えます。ただし、また会話に出てくると作り直されます。
            話に出ても覚えないようにするには「忘れる」を使ってください。
          </p>
        ) : (
          <p>
            <strong>取り消せません。</strong>
            「忘れる」と違い、元になった会話の発言も消え、作り直しても戻りません。
          </p>
        )}
        {error && <p className="mem-error">{error}</p>}
        {preview && (
          <>
            <h2>消える記憶</h2>
            <ul className="mem-preview">
              {preview.items.map((i) => (
                <li key={i.item_id}>{i.text}</li>
              ))}
            </ul>
            {itemType !== "entity" && (
              <p className="mem-dim">元になった会話の発言: {preview.messages}件</p>
            )}
            {(preview.related.length > 0 || withRelated) && (
              <label className="mem-check">
                <input
                  type="checkbox"
                  checked={withRelated}
                  onChange={(e) => setWithRelated(e.target.checked)}
                />
                同じ会話から作られたほかの記憶も消す
                {!withRelated && `(${preview.related.length}件)`}
              </label>
            )}
            {!withRelated && preview.related.length > 0 && (
              <ul className="mem-preview mem-preview--dim">
                {preview.related.map((i) => (
                  <li key={i.item_id}>{i.text}</li>
                ))}
              </ul>
            )}
            {hasBackups && (
              <label className="mem-check">
                <input
                  type="checkbox"
                  checked={oldBackups}
                  onChange={(e) => setOldBackups(e.target.checked)}
                />
                古いバックアップからも消す(前の日の記憶には戻せなくなります)
              </label>
            )}
            {!oldBackups && (
              <p className="mem-dim mem-small">
                {hasBackups && "古いバックアップには最長で約1年残ります(戻しても復活はしません)。"}
                DB を版上げしたときの複製(sentinel.db.bak-v*)にも、古い内容が残っています。
              </p>
            )}
          </>
        )}
        <div className="mem-actions">
          <button className="mem-danger" disabled={!preview || busy} onClick={() => void purge()}>
            完全に削除する
          </button>
          <button onClick={props.onCancel}>やめる</button>
        </div>
      </div>
    </div>
  );
}
