/**
 * 設定画面の「背景」欄(ADR 0122 PR3・PR4)。透明モードと部屋モードを切り替え、部屋の中身を選ぶ。
 *
 * - 透明モード: 今までどおり、デスクトップの上に体だけ立つ
 * - 部屋モード: 角を丸めた小窓に背景ごと描く。クリック透過はしない。窓の大きさはモードごとに覚える
 * 部屋の中身は「単色」「グラデーション」「ファイル」の 3 つから選ぶ。ファイルの種類(画像・HDRI・3D の部屋)は
 * 選んだファイルの拡張子で決まる(background.ts の kindForFile)。
 * ファイルは手元のものを読むだけで、アプリやリポジトリには取り込まない(git にも入れない)。
 */
import {
  DEFAULT_ROOM_COLORS,
  FILE_KINDS,
  kindForFile,
  toBackgroundMode,
  toRoomColors,
  toRoomKind,
} from "../avatar/scene/background";
import { pickRoomFile, type ShellSettings } from "./shellSettings";
import { Hint } from "./ui";

/** ファイルを使う種類の名前 */
const FILE_KIND_LABEL: Record<string, string> = {
  image: "画像",
  hdri: "HDRI(360 度の写真)",
  glb: "3D の部屋(glTF)",
};

/** パスの最後のファイル名(Windows の \ と / のどちらでも) */
const fileName = (path: string) => path.split(/[\\/]/).pop() ?? path;

export function BackgroundSection(props: {
  settings: ShellSettings;
  change: (patch: Partial<ShellSettings>) => Promise<void>;
}) {
  const { settings, change } = props;
  const mode = toBackgroundMode(settings.avatarBackgroundMode);
  const kind = toRoomKind(settings.avatarRoomKind);
  const colors = toRoomColors(settings.avatarRoomColors);
  const file = settings.avatarRoomFile;
  const usesFile = FILE_KINDS.includes(kind);
  // 選択欄の値: ファイルを使う種類はまとめて "file"
  const choice = usesFile ? "file" : kind;

  const pick = async () => {
    const path = await pickRoomFile();
    const k = path ? kindForFile(path) : null;
    if (path && k) await change({ avatarRoomFile: path, avatarRoomKind: k });
  };
  const choose = (value: string) => {
    // 「ファイル」を選んだら、前に選んだファイルの種類に戻す(まだ無ければ画像)
    if (value === "file") {
      void change({ avatarRoomKind: (file && kindForFile(file)) || "image" });
    } else {
      void change({ avatarRoomKind: value });
    }
  };
  const setColor = (i: 0 | 1, value: string) => {
    const next: [string, string] = [...colors];
    next[i] = value;
    void change({ avatarRoomColors: next });
  };

  return (
    <>
      <label className="settings__field">
        <span>背景</span>
        <select
          className="settings__select"
          value={mode}
          onChange={(e) => void change({ avatarBackgroundMode: e.target.value })}
        >
          <option value="transparent">透明(デスクトップに立つ)</option>
          <option value="room">部屋(小窓の中に背景ごと)</option>
        </select>
      </label>
      {mode === "room" && (
        <>
          <label className="settings__field">
            <span>部屋の中身</span>
            <select
              className="settings__select"
              value={choice}
              onChange={(e) => choose(e.target.value)}
            >
              <option value="solid">単色</option>
              <option value="gradient">グラデーション</option>
              <option value="file">ファイル(画像・HDRI・3D の部屋)</option>
            </select>
          </label>
          {/* 3D の部屋の外(窓の外など)にもグラデーションを使うので、色はそのときも出す */}
          {(kind === "solid" || kind === "gradient" || kind === "glb") && (
            <div className="settings__row">
              <span>{kind === "solid" ? "色" : "上の色・下の色"}</span>
              <span>
                <input
                  type="color"
                  value={colors[0]}
                  aria-label={kind === "solid" ? "色" : "上の色"}
                  onChange={(e) => setColor(0, e.target.value)}
                />
                {kind !== "solid" && (
                  <input
                    type="color"
                    value={colors[1]}
                    aria-label="下の色"
                    onChange={(e) => setColor(1, e.target.value)}
                  />
                )}
              </span>
            </div>
          )}
          {usesFile && (
            <p className="settings__note">
              {FILE_KIND_LABEL[kind]}: {file ? fileName(file) : "(まだ選んでいません)"}
            </p>
          )}
          <div className="settings__buttons">
            <button className="settings__btn" onClick={() => void pick()}>
              背景のファイルを選ぶ…
            </button>
            {!usesFile && (
              <button
                className="settings__btn"
                onClick={() => void change({ avatarRoomColors: [...DEFAULT_ROOM_COLORS] })}
              >
                色を初めに戻す
              </button>
            )}
          </div>
        </>
      )}
      <Hint summary="右クリックのメニューからも切り替えられます。">
        部屋モードでは窓の全体をクリックでき(下のアプリへは通しません)、背景をつかむと窓が動きます。
        右下の角で大きさを変えられ、大きさは透明モードと別に覚えます。
        ファイルは画像(png・jpg・webp、長い辺 2048px まで縮める)、HDRI(.hdr、横 2048px
        まで縮め、色味を光にも使う)、 3D の部屋(.glb、三角形 30 万・テクスチャ約 256MB
        まで。中の「avatar_spot」の所に立つ)。 夜は照明に合わせて背景も暗くなります。
      </Hint>
    </>
  );
}
