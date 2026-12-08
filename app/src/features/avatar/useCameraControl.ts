/**
 * アバター窓のカメラ操作(ADR 0122 PR2)。
 *
 *   - ホイール: 寄る・引く
 *   - Ctrl+左ドラッグ: アバターの周りを回る(左ドラッグだけなら、これまでどおり窓の移動・撫でる)
 *   - 右クリックメニュー・歯車: 構図(全身・バストアップ・顔)を選ぶ・正面に戻す
 *
 * 見る向きは設定(avatarCameraView)に保存し、次に起動したときも同じ見え方にする。
 * ホイールは細かく何度も届くので、止まってから 0.4 秒後にまとめて保存する(設定ファイルを書きすぎない)。
 */
import { useCallback, useEffect, useRef } from "react";
import type { AvatarStage } from "./avatarStage";
import {
  clampView,
  DEFAULT_VIEW,
  dragView,
  toCameraPreset,
  wheelView,
  type CameraPreset,
  type CameraView,
} from "./scene/camera";
import { updateSettings, type ShellSettings } from "../settings/shellSettings";

/** 保存を待つ時間(ミリ秒)。ホイールを回し終えてから書く */
const SAVE_DELAY_MS = 400;
/** 自分で動かした直後に届いた設定の知らせは、カメラに当てない(古い値に跳ね戻るのを防ぐ) */
const ECHO_GUARD_MS = 1500;

export function useCameraControl(
  stage: () => AvatarStage | null,
  canvas: () => HTMLCanvasElement | null,
  shell: ShellSettings,
  options: { inTauri: boolean; ready: boolean },
) {
  const { inTauri, ready } = options;
  // いまの構図と見る向き。ドラッグ中は設定を待たずにここを書き換えて、すぐ舞台へ当てる
  const preset = useRef<CameraPreset>("full");
  const view = useRef<CameraView>(DEFAULT_VIEW);
  const lastLocal = useRef(0);
  const saveTimer = useRef<number | undefined>(undefined);
  const rotating = useRef(false);
  // 保存するときに、ほかの設定を古い値で上書きしないよう、最新の設定を持っておく
  const shellRef = useRef(shell);
  useEffect(() => {
    shellRef.current = shell;
  }, [shell]);

  /** 設定へ書く(Tauri の外では書く先が無いので、見た目だけ変える) */
  const save = useCallback(
    (patch: Partial<ShellSettings>, delay: number) => {
      if (!inTauri) return;
      window.clearTimeout(saveTimer.current);
      saveTimer.current = window.setTimeout(() => {
        void updateSettings({ ...shellRef.current, ...patch }).catch((e: unknown) =>
          console.warn("カメラの向きを保存できませんでした:", e),
        );
      }, delay);
    },
    [inTauri],
  );
  useEffect(() => () => window.clearTimeout(saveTimer.current), []);

  /** 舞台へ当てる */
  const apply = useCallback(() => {
    stage()?.setCamera(preset.current, view.current);
  }, [stage]);

  // 設定(歯車・ほかの窓)で変わったら当てる。自分で動かした直後の知らせは無視する
  useEffect(() => {
    if (performance.now() - lastLocal.current < ECHO_GUARD_MS) return;
    preset.current = toCameraPreset(shell.avatarCameraPreset);
    view.current = clampView(shell.avatarCameraView);
    apply();
  }, [shell.avatarCameraPreset, shell.avatarCameraView, apply, ready]);

  /** 見る向きをここで変えた(ホイール・ドラッグ) */
  const setLocalView = useCallback(
    (next: CameraView, delay: number) => {
      view.current = next;
      lastLocal.current = performance.now();
      apply();
      save({ avatarCameraView: next }, delay);
    },
    [apply, save],
  );

  // ホイール。React の onWheel は passive で preventDefault できないので、直接付ける
  useEffect(() => {
    const el = canvas();
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      if (!ready) return;
      e.preventDefault();
      // 行単位のホイール(deltaMode 1)はピクセルに直す
      const dy = e.deltaMode === 1 ? e.deltaY * 40 : e.deltaY;
      setLocalView(wheelView(view.current, dy), SAVE_DELAY_MS);
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [canvas, ready, setLocalView]);

  /**
   * 左ボタンを押したときに呼ぶ。Ctrl が押されていれば回し始めて true を返す
   * (呼ぶ側は true なら、撫でる・窓を動かすの判定をしない)
   */
  const startRotate = useCallback(
    (e: React.MouseEvent): boolean => {
      if (!e.ctrlKey || !ready) return false;
      rotating.current = true;
      let lastX = e.clientX;
      let lastY = e.clientY;
      const onMove = (ev: MouseEvent) => {
        const next = dragView(view.current, ev.clientX - lastX, ev.clientY - lastY);
        lastX = ev.clientX;
        lastY = ev.clientY;
        // ドラッグ中は保存しない(離したときに 1 回だけ書く)
        view.current = next;
        lastLocal.current = performance.now();
        apply();
      };
      const onUp = () => {
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        rotating.current = false;
        lastLocal.current = performance.now();
        save({ avatarCameraView: view.current }, 0);
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
      return true;
    },
    [ready, apply, save],
  );

  /** 構図を選ぶ(右クリックメニュー)。見る向きは正面に戻す */
  const choosePreset = useCallback(
    (p: CameraPreset) => {
      preset.current = p;
      view.current = DEFAULT_VIEW;
      lastLocal.current = performance.now();
      apply();
      save({ avatarCameraPreset: p, avatarCameraView: DEFAULT_VIEW }, 0);
    },
    [apply, save],
  );

  /** 正面に戻す(構図はそのまま) */
  const resetView = useCallback(() => setLocalView(DEFAULT_VIEW, 0), [setLocalView]);

  /** 回している最中か(クリック透過を止めておくため) */
  const isRotating = useCallback(() => rotating.current, []);

  return { startRotate, choosePreset, resetView, isRotating };
}
