// 歯車の「モーションフォルダ」(ADR 0121 PR5)。.vrma・.fbx を置いたフォルダを選び、
// どのファイルがどの仕草に使われるかを一覧で見せる(決め方はアバター窓と同じ clipMap.ts)。
// ファイルは git の外(persona_private\motions\ など)に置く。アプリやリポジトリには取り込まない。
import { useEffect, useState } from "react";
import {
  CLIP_LABEL,
  resolveMotions,
  type ClipName,
  type MotionPlan,
} from "../avatar/motion/clipMap";
import { listAvatarMotions, pickMotionDir, type ShellSettings } from "./shellSettings";

type Props = {
  settings: ShellSettings;
  change: (patch: Partial<ShellSettings>) => Promise<void>;
};

export function MotionFolderSection({ settings, change }: Props) {
  const dir = settings.avatarMotionDir;
  // 読んだ一覧は「どのフォルダの一覧か」と一緒に持つ(フォルダを替えた直後に古い一覧を出さない)
  const [listed, setListed] = useState<{
    dir: string;
    plan: MotionPlan | null;
    error: string | null;
  } | null>(null);

  // フォルダが変わったら一覧を読み直す
  useEffect(() => {
    if (!dir) return;
    let cancelled = false;
    listAvatarMotions()
      .then((f) => {
        const plan = f ? resolveMotions(f.files, f.mapping) : null;
        if (!cancelled) setListed({ dir, plan, error: null });
      })
      .catch((e: unknown) => {
        if (!cancelled) setListed({ dir, plan: null, error: String(e) });
      });
    return () => {
      cancelled = true;
    };
  }, [dir]);

  const current = listed && listed.dir === dir ? listed : null;
  const plan = current?.plan ?? null;
  const error = current?.error ?? null;
  const pick = async () => {
    const path = await pickMotionDir();
    if (path) await change({ avatarMotionDir: path });
  };
  const used = plan ? (Object.entries(plan.use) as [ClipName, string][]) : [];

  return (
    <div className="settings__field">
      <span>モーションフォルダ(.vrma・.fbx)</span>
      <code className="settings__path">{dir ?? "未設定(コードで作った動きだけ)"}</code>
      <div className="settings__buttons">
        <button className="settings__btn" onClick={() => void pick()}>
          フォルダを選ぶ…
        </button>
        {dir && (
          <button className="settings__btn" onClick={() => void change({ avatarMotionDir: null })}>
            解除
          </button>
        )}
      </div>
      {error && <p className="settings__note">⚠ {error}</p>}
      {plan && (
        <ul className="settings__note">
          {used.length === 0 && <li>使えるファイルがありません</li>}
          {used.map(([name, file]) => (
            <li key={name}>
              {CLIP_LABEL[name]}: {file}
            </li>
          ))}
          {plan.unused.length > 0 && <li>使っていない: {plan.unused.join(", ")}</li>}
          {plan.problems.map((p) => (
            <li key={p}>⚠ {p}</li>
          ))}
        </ul>
      )}
      <p className="settings__note">
        ファイル名を仕草の名前(bow.vrma・wave.fbx・待機ポーズは
        idle.vrma)にすると、その仕草の代わりに再生します。 名前を変えたくないときは、同じフォルダの
        motions.yaml に「bow: お辞儀.vrma」のように書きます。
        読めたかどうかはアバターの試験パネル(ダブルクリック)に出ます。素材の利用規約は配布元で確かめてください。
      </p>
    </div>
  );
}
