/**
 * 歯車の「見た目」タブ(ADR 0126 PR1)。アバターを出すか・モデル・衣装・カメラと照明・背景・起動画面。
 * 以前は「アバター」欄の前半にあったもの。値と保存のしかたは変えていない(シェルの設定 settings.rs が正)。
 */
import { BackgroundSection } from "./BackgroundSection";
import { OutfitSection } from "./OutfitSection";
import { StageSection } from "./StageSection";
import { pickVrmFile, type ShellSettings } from "./shellSettings";
import { Hint, SelectField, ToggleRow } from "./ui";
import {
  BUBBLE_STYLE_OPTIONS,
  HUD_COLOR_OPTIONS,
  HUD_MOTION_OPTIONS,
  THEME_OPTIONS,
  toBubbleStyle,
  toHudColor,
  toHudMotion,
  toTheme,
} from "../../theme/theme";

export function LookTab(props: {
  settings: ShellSettings;
  change: (patch: Partial<ShellSettings>) => Promise<void>;
}) {
  const { settings, change } = props;

  const pickModel = async () => {
    const path = await pickVrmFile();
    if (path) await change({ avatarModelPath: path });
  };

  const hud = toTheme(settings.uiTheme) === "hud";

  return (
    <>
      {/* テーマ(ADR 0128)。HUD を選んだときだけ、色と動きの行を出す */}
      <section>
        <h2>テーマ</h2>
        <SelectField
          label="画面のテーマ"
          value={toTheme(settings.uiTheme)}
          options={THEME_OPTIONS}
          onChange={(v) => void change({ uiTheme: v })}
          hint="チャット・記憶・歯車の窓に効きます。変えるとすぐ切り替わり、再起動はいりません。"
        />
        {hud && (
          <>
            <SelectField
              child
              label="HUD の色"
              value={toHudColor(settings.hudColor)}
              options={HUD_COLOR_OPTIONS}
              onChange={(v) => void change({ hudColor: v })}
            />
            <SelectField
              child
              label="HUD の動き"
              value={toHudMotion(settings.hudMotion)}
              options={HUD_MOTION_OPTIONS}
              onChange={(v) => void change({ hudMotion: v })}
              hint="左上の声のアイコンや足元の声の輪など、動く飾りの量です。Windows のアニメーション効果をオフにしていると、ここに関係なく止まります。"
            />
            <SelectField
              child
              label="アバターの吹き出し"
              value={toBubbleStyle(settings.avatarBubbleStyle)}
              options={BUBBLE_STYLE_OPTIONS}
              onChange={(v) => void change({ avatarBubbleStyle: v })}
              hint="右クリックのメニューも同じ見た目になります。いつものテーマでは白い紙のままです。"
            />
          </>
        )}
        <ToggleRow
          label="アバターの足元に声の輪を出す"
          checked={settings.avatarVoiceRing}
          onChange={(on) => void change({ avatarVoiceRing: on })}
          hint="話す・聞くに合わせて脈打ち、考え中は弧が回ります。顔や胸から上の構図では、窓の下のふちに細い弧で出します。いつものテーマでも出せます。"
        />
        <ToggleRow
          label="アバターの横に浮かぶパネルを出す"
          checked={settings.avatarPanels}
          onChange={(on) => void change({ avatarPanels: on })}
          hint="調べものの出典・道具でしたこと・動いているタイマーの残り時間を、アバターの左下に小さく出します。一度に1枚で、しばらくすると消えます(タイマーは鳴るまで)。"
        />
        <ToggleRow
          label="PC の様子を出す"
          checked={settings.vitalsVisible}
          onChange={(on) => void change({ vitalsVisible: on })}
          hint="チャット窓の上の帯に CPU・RAM・GPU・VRAM の小さなリングを出します。8割を超えると琥珀色、エヴァのモデルが GPU に載り切らず遅くなっているときは VRAM が赤になります。マウスを乗せると詳しく出ます。"
        />
      </section>

      <section>
        <h2>アバター</h2>
        <ToggleRow
          label="アバターを表示する"
          checked={settings.avatarVisible}
          onChange={(on) => void change({ avatarVisible: on })}
        />
        <ToggleRow
          label="常に最前面に表示"
          checked={settings.avatarAlwaysOnTop}
          onChange={(on) => void change({ avatarAlwaysOnTop: on })}
        />
        <div className="settings__field">
          <span>モデル(.vrm)</span>
          <code className="settings__path">{settings.avatarModelPath ?? "未設定"}</code>
          <div className="settings__buttons">
            <button className="settings__btn" onClick={() => void pickModel()}>
              ファイルを選ぶ…
            </button>
            {settings.avatarModelPath && (
              <button
                className="settings__btn"
                onClick={() => void change({ avatarModelPath: null })}
              >
                解除
              </button>
            )}
          </div>
          <Hint summary="手元のファイルを読むだけで、アプリには取り込みません。">
            モデルはリポジトリにも入れません。配布規約(再配布・商用・表現の制限)を守って使ってください。
            アバターを掴むと窓ごと動かせ、ダブルクリックで状態・表情・口パクの試験パネルが開きます。
          </Hint>
        </div>
      </section>

      <section>
        <h2>衣装</h2>
        <OutfitSection settings={settings} change={change} />
      </section>

      {/* カメラ・照明・描画(ADR 0122)。プリセットの中身は avatar/scene/camera.ts・lighting.ts */}
      <section>
        <h2>カメラ・照明・描画</h2>
        <StageSection settings={settings} change={change} />
      </section>

      {/* 背景(ADR 0122 PR3)。透明モード / 部屋モード */}
      <section>
        <h2>背景</h2>
        <BackgroundSection settings={settings} change={change} />
      </section>

      {/* 起動画面(ADR 0127)。先読みのオンオフはコアの設定なので「行動」タブに置く */}
      <section>
        <h2>起動画面</h2>
        <ToggleRow
          label="起動画面を出す"
          checked={settings.startupSplash}
          onChange={(on) => void change({ startupSplash: on })}
          hint={
            <>
              起動してから話せるようになるまでの間、回るリングと「E.V.A.」の画面を出します。
              オフにすると、すぐアバターとチャットを出します(つながるまでは「接続中」の表示)。次の起動から効きます。
            </>
          }
        />
      </section>
    </>
  );
}
