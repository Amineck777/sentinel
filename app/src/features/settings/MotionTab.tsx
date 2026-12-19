/**
 * 歯車の「動き」タブ(ADR 0126 PR1)。クリックの通し方・目線・待機ポーズ・仕草・吹き出し・表情・居眠り・触れ合い。
 * 以前は「アバター」欄の後半(ふるまい・触れ合い)にあったもの。値と保存のしかたは変えていない。
 */
import { toGestureLevel } from "../avatar/motion/gestures";
import { GestureTry } from "./GestureTry";
import { MotionFolderSection } from "./MotionFolderSection";
import type { ShellSettings } from "./shellSettings";
import { SelectField, SliderField, ToggleRow } from "./ui";

const IDLE_POSES = [
  { value: "folded", label: "手を前で組む" },
  { value: "down", label: "腕を下ろす" },
] as const;

const GESTURE_LEVELS = [
  { value: "none", label: "なし" },
  { value: "low", label: "控えめ" },
  { value: "normal", label: "ふつう" },
  { value: "high", label: "多め" },
] as const;

export function MotionTab(props: {
  settings: ShellSettings;
  change: (patch: Partial<ShellSettings>) => Promise<void>;
}) {
  const { settings, change } = props;

  return (
    <>
      <section>
        <h2>ふるまい</h2>
        <ToggleRow
          label="体以外はクリックを下のアプリへ通す"
          checked={settings.avatarClickThrough}
          onChange={(on) => void change({ avatarClickThrough: on })}
        />
        <ToggleRow
          label="マウスを目で追う"
          checked={settings.avatarFollowCursor}
          onChange={(on) => void change({ avatarFollowCursor: on })}
        />
        <SliderField
          label={
            <>
              居眠りするまで:{" "}
              {settings.avatarSleepMinutes === 0
                ? "居眠りしない"
                : `操作が無いまま ${settings.avatarSleepMinutes} 分`}
            </>
          }
          min={0}
          max={60}
          step={1}
          value={settings.avatarSleepMinutes}
          onChange={(v) => void change({ avatarSleepMinutes: v })}
          hint="深夜(0〜5 時)は 3 分で眠くなります。話しかけるか、アバターに触れると起きます。"
        />
      </section>

      <section>
        <h2>仕草</h2>
        <SelectField
          label="待機ポーズ"
          value={settings.avatarIdlePose === "down" ? "down" : "folded"}
          options={IDLE_POSES}
          onChange={(v) => void change({ avatarIdlePose: v })}
          hint="モデルによって手が体にめり込むときは「腕を下ろす」にしてください。"
        />
        <ToggleRow
          label="待機中にときどき仕草をする(髪を整える・あくびなど)"
          checked={settings.avatarIdleActions}
          onChange={(on) => void change({ avatarIdleActions: on })}
        />
        <SelectField
          label="会話の仕草の量(お辞儀・胸に手・手で示すなど)"
          value={toGestureLevel(settings.avatarGestureLevel)}
          options={GESTURE_LEVELS}
          onChange={(v) => void change({ avatarGestureLevel: v })}
        />
        <GestureTry />
        <MotionFolderSection settings={settings} change={change} />
      </section>

      <section>
        <h2>吹き出しと表情</h2>
        <ToggleRow
          label="頭の上に吹き出しを出す"
          checked={settings.avatarBubble}
          onChange={(on) => void change({ avatarBubble: on })}
        />
        <SliderField
          child
          label={`吹き出しを消すまで: 話し終えてから ${settings.avatarBubbleSeconds} 秒`}
          min={2}
          max={20}
          step={1}
          value={settings.avatarBubbleSeconds}
          disabled={!settings.avatarBubble}
          onChange={(v) => void change({ avatarBubbleSeconds: v })}
        />
        <SliderField
          label={`表情の強さ: ${Math.round(settings.avatarEmotionStrength * 100)}%`}
          min={0}
          max={1}
          step={0.05}
          value={settings.avatarEmotionStrength}
          onChange={(v) => void change({ avatarEmotionStrength: v })}
          hint="表情は返事の言葉から控えめに決めます(モデルが [joy] のような感情タグを書けば、そちらを優先)。"
        />
      </section>

      {/* アバターに触れる機能(ADR 0120)。細かい値は config.yaml の touch: 節 */}
      <section>
        <h2>触れ合い</h2>
        <ToggleRow
          label="アバターに触れる(つつく・頭を撫でる)"
          checked={settings.avatarTouch}
          onChange={(on) => void change({ avatarTouch: on })}
          hint="左クリックでつつく、頭や髪の上で小さく往復すると撫でる。オフにすると、左クリックは窓の移動だけになります。"
        />
        <ToggleRow
          child
          label="触れたときのセリフを読み上げる"
          checked={settings.avatarTouchVoice}
          disabled={!settings.avatarTouch}
          onChange={(on) => void change({ avatarTouchVoice: on })}
          hint="読み上げは「声」タブで読み上げがオンのときだけ。"
        />
        <ToggleRow
          child
          label="ときどき LLM に一言を作らせる"
          checked={settings.avatarTouchLlm}
          disabled={!settings.avatarTouch}
          onChange={(on) => void change({ avatarTouchLlm: on })}
          hint="オフにすると決まったセリフだけになり、軽くなります。"
        />
      </section>
    </>
  );
}
