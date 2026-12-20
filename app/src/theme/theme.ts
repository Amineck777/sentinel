/**
 * 画面のテーマ(ADR 0128)。「いつもの」と「HUD」(JARVIS 風。暗い地にシアンの細い線)を切り替える。
 *
 * しくみ: <html> に data-theme / data-hud-color / data-hud-motion を付けるだけ。
 * 色は theme/tokens.css(いつもの)と theme/hud.css(HUD の上書き)の CSS 変数で決まるので、
 * 画面の部品はテーマを知らなくてよい。付け替えは歯車で変えた瞬間に全部の窓へ届く
 * (シェルの settings://changed を各窓が受け取る)ので、再起動はいらない。
 */
import { useEffect } from "react";
import {
  DEFAULT_SHELL_SETTINGS,
  type ShellSettings,
  useShellSettings,
} from "../features/settings/shellSettings";

export type Theme = "hud" | "classic";
export type HudColor = "cyan" | "amber" | "white";
export type HudMotion = "normal" | "low" | "off";

export const THEME_OPTIONS: readonly { value: Theme; label: string }[] = [
  { value: "hud", label: "HUD(暗い地に光る細い線)" },
  { value: "classic", label: "いつもの" },
];
export const HUD_COLOR_OPTIONS: readonly { value: HudColor; label: string }[] = [
  { value: "cyan", label: "シアン(起動画面と同じ)" },
  { value: "amber", label: "琥珀" },
  { value: "white", label: "白" },
];
export const HUD_MOTION_OPTIONS: readonly { value: HudMotion; label: string }[] = [
  { value: "normal", label: "ふつう" },
  { value: "low", label: "少なめ(回る輪を止め、声の波だけゆっくり)" },
  { value: "off", label: "止める" },
];

/** アバターの吹き出しとメニューの見た目(ADR 0128 PR2) */
export type BubbleStyle = "hud" | "paper";
export const BUBBLE_STYLE_OPTIONS: readonly { value: BubbleStyle; label: string }[] = [
  { value: "hud", label: "HUD(暗い板に光る枠)" },
  { value: "paper", label: "白い紙(これまでどおり)" },
];
export function toBubbleStyle(v: string | null | undefined): BubbleStyle {
  return v === "paper" ? "paper" : "hud";
}
/**
 * 実際に使う吹き出しの見た目。いつものテーマでは白い紙のまま
 * (HUD の板は HUD の色の変数を使うので、いつものテーマでは色がそろわないため)
 */
export function bubbleStyleIn(view: ThemeView, setting: string | null | undefined): BubbleStyle {
  return view.theme === "hud" ? toBubbleStyle(setting) : "paper";
}

/** 設定の文字列を知っている値に読み替える。知らない値は既定(Rust の normalize_theme と同じ考え) */
export function toTheme(v: string | null | undefined): Theme {
  return v === "classic" ? "classic" : "hud";
}
export function toHudColor(v: string | null | undefined): HudColor {
  return v === "amber" || v === "white" ? v : "cyan";
}
export function toHudMotion(v: string | null | undefined): HudMotion {
  return v === "low" || v === "off" ? v : "normal";
}

export type ThemeView = { theme: Theme; color: HudColor; motion: HudMotion };

/**
 * 設定から、画面に付けるテーマを決める。ブラウザ開発(Tauri が無い)ではシェルの設定が無いので、
 * アドレスの ?theme=classic&hudColor=amber&hudMotion=off で試せるようにする(見た目の確認用)
 */
export function themeView(settings: ShellSettings | null, search = ""): ThemeView {
  const s = settings ?? DEFAULT_SHELL_SETTINGS;
  const q = new URLSearchParams(search);
  return {
    theme: toTheme(q.get("theme") ?? s.uiTheme),
    color: toHudColor(q.get("hudColor") ?? s.hudColor),
    motion: toHudMotion(q.get("hudMotion") ?? s.hudMotion),
  };
}

/** <html> に印を付ける。CSS はこの印だけを見る */
export function applyTheme(root: HTMLElement, view: ThemeView): void {
  root.dataset.theme = view.theme;
  root.dataset.hudColor = view.color;
  root.dataset.hudMotion = view.motion;
}

/**
 * JS で動かす所(声のアイコンなど)が使う、本当の動きの量。CSS は data-hud-motion と
 * prefers-reduced-motion を自分で見るので、これは JS のためだけ。
 * Windows の「アニメーション効果」をオフにしている人には、歯車の設定に関係なく動きを止める
 */
export function effectiveMotion(motion: HudMotion): HudMotion {
  if (
    typeof window !== "undefined" &&
    window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
  ) {
    return "off";
  }
  return motion;
}

/** 窓の一番外で 1 回呼ぶ。シェルの設定が変わるたびに <html> の印を付け直し、今のテーマを返す */
export function useAppliedTheme(): ThemeView {
  const { settings } = useShellSettings();
  const view = themeView(settings, window.location.search);
  const { theme, color, motion } = view;
  useEffect(() => {
    applyTheme(document.documentElement, { theme, color, motion });
  }, [theme, color, motion]);
  return view;
}
