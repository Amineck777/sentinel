/**
 * 設定画面の「衣装」欄。アバターの部位(マテリアル)をチェックボックスで並べ、
 * 外すとその部位がすぐに消える(学習ノート 18)。
 *
 * - 部位の一覧はアバター窓がモデルを読んだときに Rust へ報告する(src-tauri/src/outfit.rs)。
 *   ここはそれを聞いて並べるだけで、モデルのファイルは読まない
 * - 隠した部位は設定(avatarHiddenParts)にモデルごとに保存される。保存されると
 *   settings://changed がアバター窓へ届き、そちらで表示が切り替わる
 */
import { useEffect, useState } from "react";
import { Hint } from "./ui";
import {
  getAvatarParts,
  hiddenPartsOf,
  onAvatarParts,
  type AvatarParts,
  type ShellSettings,
} from "./shellSettings";

export function OutfitSection(props: {
  settings: ShellSettings;
  change: (patch: Partial<ShellSettings>) => Promise<void>;
}) {
  const { settings, change } = props;
  const [parts, setParts] = useState<AvatarParts | null>(null);

  // 今の一覧を聞き、その後はアバター窓がモデルを読み直すたびに受け取る
  useEffect(() => {
    let unlisten: (() => void) | undefined;
    let cancelled = false;
    getAvatarParts()
      .then((p) => !cancelled && setParts(p))
      .catch(() => {});
    void onAvatarParts((p) => setParts(p)).then((u) => {
      if (cancelled) u();
      else unlisten = u;
    });
    return () => {
      cancelled = true;
      unlisten?.();
    };
  }, []);

  const modelPath = settings.avatarModelPath;
  if (!modelPath) {
    return <p className="settings__note">モデル(.vrm)を選ぶと、ここに衣装の部位が並びます。</p>;
  }
  // 一覧がまだ無い・別のモデルのもの(モデルを選び直した直後など)なら、読み込みを待つ
  if (!parts || parts.modelPath !== modelPath) {
    return (
      <p className="settings__note">
        アバターがモデルを読み込むと、ここに部位が並びます(アバターを表示していないときは、
        一度表示してください)。
      </p>
    );
  }

  const hidden = new Set(hiddenPartsOf(settings, modelPath));
  // 1つの部位の表示/非表示を切り替えて保存する。他のモデルの設定はそのまま残す
  const toggle = (name: string, visible: boolean) => {
    const next = new Set(hidden);
    if (visible) next.delete(name);
    else next.add(name);
    void change({
      avatarHiddenParts: { ...settings.avatarHiddenParts, [modelPath]: [...next] },
    });
  };
  const showAll = () =>
    void change({ avatarHiddenParts: { ...settings.avatarHiddenParts, [modelPath]: [] } });
  // 一覧に無い名前(モデルを作り直してマテリアル名が変わったなど)は数に入れない
  const hiddenCount = parts.parts.filter((n) => hidden.has(n)).length;

  return (
    <>
      <Hint summary="チェックを外した部位を隠します。">
        部位はモデルの「マテリアル」の単位です。モデルごとに覚えて、次の起動でも同じ着こなしで出てきます。
      </Hint>
      <ul className="settings__parts">
        {parts.parts.map((name) => (
          <li key={name}>
            <label className="settings__row">
              <span className="settings__part-name" title={name}>
                {name}
              </span>
              <input
                type="checkbox"
                checked={!hidden.has(name)}
                onChange={(e) => toggle(name, e.target.checked)}
              />
            </label>
          </li>
        ))}
      </ul>
      <div className="settings__buttons">
        <span className="settings__note">
          {parts.parts.length} 部位中 {hiddenCount} 部位を隠しています
        </span>
        {hiddenCount > 0 && (
          <button className="settings__btn" onClick={showAll}>
            すべて表示
          </button>
        )}
      </div>
    </>
  );
}
