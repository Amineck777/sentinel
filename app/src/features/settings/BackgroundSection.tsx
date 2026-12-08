/**
 * 設定画面の「背景」欄(ADR 0122 PR3)。透明モードと部屋モードを切り替え、部屋の中身を選ぶ。
 *
 * - 透明モード: 今までどおり、デスクトップの上に体だけ立つ
 * - 部屋モード: 角を丸めた小窓に背景ごと描く。クリック透過はしない。窓の大きさはモードごとに覚える
 * 背景の画像は手元のファイルを読むだけで、アプリやリポジトリには取り込まない(git にも入れない)。
 */
import {
  DEFAULT_ROOM_COLORS,
  toBackgroundMode,
  toRoomColors,
  toRoomKind,
  type RoomKind,
} from "../avatar/scene/background";
import { pickRoomImage, type ShellSettings } from "./shellSettings";

const KIND_LABEL: Record<RoomKind, string> = {
  solid: "単色",
  gradient: "グラデーション",
  image: "画像",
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

  const pick = async () => {
    const path = await pickRoomImage();
    if (path) await change({ avatarRoomFile: path, avatarRoomKind: "image" });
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
              value={kind}
              onChange={(e) => void change({ avatarRoomKind: e.target.value })}
            >
              {(Object.keys(KIND_LABEL) as RoomKind[]).map((k) => (
                <option key={k} value={k}>
                  {KIND_LABEL[k]}
                </option>
              ))}
            </select>
          </label>
          {kind !== "image" && (
            <div className="settings__row">
              <span>{kind === "solid" ? "色" : "上の色・下の色"}</span>
              <span>
                <input
                  type="color"
                  value={colors[0]}
                  aria-label={kind === "solid" ? "色" : "上の色"}
                  onChange={(e) => setColor(0, e.target.value)}
                />
                {kind === "gradient" && (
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
          {kind === "image" && (
            <p className="settings__note">
              画像:{" "}
              {settings.avatarRoomFile ? fileName(settings.avatarRoomFile) : "(まだ選んでいません)"}
            </p>
          )}
          <div className="settings__buttons">
            <button className="settings__btn" onClick={() => void pick()}>
              背景の画像を選ぶ…
            </button>
            {kind !== "image" && (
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
      <p className="settings__note">
        部屋モードでは窓の全体をクリックでき(下のアプリへは通しません)、背景をつかむと窓が動きます。
        右下の角で大きさを変えられ、大きさは透明モードと別に覚えます。右クリックのメニューからも切り替えられます。
        画像(png・jpg・webp)は長い辺 2048px
        まで縮めて使います。夜は照明に合わせて背景も暗くなります。
      </p>
    </>
  );
}
