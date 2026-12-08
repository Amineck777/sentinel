/**
 * 設定画面の「カメラ・照明・描画」欄(ADR 0122 PR1・PR2)。アバター窓の舞台のうち、毎日触る値だけをここに出す。
 * プリセットの中身(朝昼夕夜の明るさ・色)はコードの定数(avatar/scene/lighting.ts)で、
 * 調整のしかたは MAINTENANCE.md「アバターの舞台」に書いてある(設定のルール M5)。
 *
 * 保存されると settings://changed がアバター窓へ届き、そちらで光と FPS が切り替わる。
 */
import { useEffect, useState } from "react";
import {
  CUSTOM_RANGE,
  DEFAULT_LIGHT_CUSTOM,
  sanitizeCustom,
  timeOfDayAt,
  toLightPreset,
  type LightCustom,
  type LightPreset,
  type TimeOfDay,
} from "../avatar/scene/lighting";
import { FPS_CAP_CHOICES, toFpsCap } from "../avatar/scene/renderBudget";
import {
  clampView,
  DEFAULT_VIEW,
  isDefaultView,
  toCameraPreset,
  type CameraPreset,
} from "../avatar/scene/camera";
import type { ShellSettings } from "./shellSettings";

const PRESET_LABEL: Record<LightPreset, string> = {
  auto: "時計に合わせる",
  morning: "朝",
  day: "昼",
  evening: "夕",
  night: "夜",
  custom: "自分で調整",
};
const CAMERA_LABEL: Record<CameraPreset, string> = {
  full: "全身",
  bust: "胸から上",
  face: "顔",
};
const TIME_LABEL: Record<TimeOfDay, string> = {
  morning: "朝",
  day: "昼",
  evening: "夕",
  night: "夜",
};

/** 「自分で調整」のスライダー。範囲は lighting.ts の CUSTOM_RANGE(手で書いた値もそこへ収める) */
const SLIDERS: { key: keyof LightCustom; label: (v: number) => string; step: number }[] = [
  { key: "keyIntensity", label: (v) => `主光源の明るさ: ${v.toFixed(1)}`, step: 0.1 },
  {
    key: "keyAzimuth",
    label: (v) =>
      `主光源の向き: ${v === 0 ? "正面" : v > 0 ? `右から ${v} 度` : `左から ${-v} 度`}`,
    step: 5,
  },
  { key: "keyElevation", label: (v) => `主光源の高さ: ${v} 度`, step: 5 },
  {
    key: "keyKelvin",
    label: (v) => `色味: ${v}K(${v < 3500 ? "暖かい" : v < 5500 ? "ふつう" : "白い"})`,
    step: 100,
  },
  { key: "ambientIntensity", label: (v) => `まわりの明るさ: ${v.toFixed(2)}`, step: 0.05 },
];

export function StageSection(props: {
  settings: ShellSettings;
  change: (patch: Partial<ShellSettings>) => Promise<void>;
}) {
  const { settings, change } = props;
  const preset = toLightPreset(settings.avatarLightPreset);
  const custom = sanitizeCustom(settings.avatarLightCustom);
  const now = useMinuteClock();

  const setCustom = (key: keyof LightCustom, value: number) =>
    void change({ avatarLightCustom: { ...custom, [key]: value } });

  const view = clampView(settings.avatarCameraView);

  return (
    <>
      {/* カメラ(PR2)。構図を変えたら、回した向き・寄りは正面に戻す */}
      <label className="settings__field">
        <span>カメラ</span>
        <select
          className="settings__select"
          value={toCameraPreset(settings.avatarCameraPreset)}
          onChange={(e) =>
            void change({ avatarCameraPreset: e.target.value, avatarCameraView: DEFAULT_VIEW })
          }
        >
          {(Object.keys(CAMERA_LABEL) as CameraPreset[]).map((p) => (
            <option key={p} value={p}>
              {CAMERA_LABEL[p]}
            </option>
          ))}
        </select>
      </label>
      {!isDefaultView(view) && (
        <div className="settings__buttons">
          <button
            className="settings__btn"
            onClick={() => void change({ avatarCameraView: DEFAULT_VIEW })}
          >
            正面に戻す(いま: 左右 {Math.round(view.yaw)} 度・上下 {Math.round(view.pitch)} 度・寄り{" "}
            {Math.round(100 / view.zoom)}%)
          </button>
        </div>
      )}
      <p className="settings__note">
        アバターの上でホイールを回すと寄る・引く、Ctrl を押しながら左ドラッグで周りを回れます。
        右クリックのメニューからも構図を選べます。
      </p>

      <label className="settings__field">
        <span>
          照明
          {preset === "auto" && `(いまは${TIME_LABEL[timeOfDayAt(now)]})`}
        </span>
        <select
          className="settings__select"
          value={preset}
          onChange={(e) => void change({ avatarLightPreset: e.target.value })}
        >
          {(Object.keys(PRESET_LABEL) as LightPreset[]).map((p) => (
            <option key={p} value={p}>
              {PRESET_LABEL[p]}
            </option>
          ))}
        </select>
      </label>
      {preset === "custom" && (
        <>
          {SLIDERS.map(({ key, label, step }) => (
            <label className="settings__field" key={key}>
              <span>{label(custom[key])}</span>
              <input
                type="range"
                min={CUSTOM_RANGE[key].min}
                max={CUSTOM_RANGE[key].max}
                step={step}
                value={custom[key]}
                onChange={(e) => setCustom(key, Number(e.target.value))}
              />
            </label>
          ))}
          <div className="settings__buttons">
            <button
              className="settings__btn"
              onClick={() => void change({ avatarLightCustom: { ...DEFAULT_LIGHT_CUSTOM } })}
            >
              昼の値に戻す
            </button>
          </div>
        </>
      )}
      <label className="settings__row">
        <span>足元に影を出す</span>
        <input
          type="checkbox"
          checked={settings.avatarGroundShadow}
          onChange={(e) => void change({ avatarGroundShadow: e.target.checked })}
        />
      </label>
      <label className="settings__field">
        <span>FPS の上限(1 秒に描く回数)</span>
        <select
          className="settings__select"
          value={toFpsCap(settings.avatarFpsCap)}
          onChange={(e) => void change({ avatarFpsCap: Number(e.target.value) })}
        >
          {FPS_CAP_CHOICES.map((f) => (
            <option key={f} value={f}>
              {f}
              {f === 45 ? "(既定)" : ""}
            </option>
          ))}
        </select>
      </label>
      <p className="settings__note">
        「時計に合わせる」は朝 6 時・昼 10 時・夕 16 時・夜 19 時の前後 30
        分で、ゆっくり切り替わります。 FPS は LLM と GPU を分け合うので 45
        が既定です。居眠り中や窓が隠れているときは、これよりさらに下げています。
      </p>
    </>
  );
}

/** いまの時刻(0:00 からの分)。「いまは昼」の表示のため、1 分ごとに読み直す */
function useMinuteClock(): number {
  const read = () => {
    const d = new Date();
    return d.getHours() * 60 + d.getMinutes();
  };
  const [minutes, setMinutes] = useState(read);
  useEffect(() => {
    const id = window.setInterval(() => setMinutes(read()), 60_000);
    return () => window.clearInterval(id);
  }, []);
  return minutes;
}
