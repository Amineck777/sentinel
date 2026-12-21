// アバター試作ページ(ロードマップ v1.2 段階A: 表示・表情・口パク)。
// http://localhost:5173/avatar.html で開く。モデルはリポジトリに入れず、
// app/.env.local の SENTINEL_AVATAR_VRM(開発サーバーが /__avatar/model.vrm で返す)か、ドラッグ&ドロップで読む。
//
// Tauri の avatar 窓(透明・枠なし・最前面)に載ったときは「デスクトップ表示」になる:
// 背景を透明にし、操作パネルを隠し、ドラッグで窓ごと動かす。ダブルクリックでパネルを出し入れする。
// 体以外の透明な部分はクリックが下のアプリへ通る(useClickThrough)。状態・吹き出し・表情は
// チャット窓からの合図で動く(useAvatarBehavior, ADR 0114)。
// 左クリックは「タッチ・撫で・窓の移動」を押し方で見分ける(touchGesture.ts・touchParts.ts。アバターに触れる機能)。
import type { IdleActionName } from "./motion/idleLife";
import { GESTURE_LABEL as MOTION_LABEL, GESTURE_NAMES, toGestureLevel } from "./motion/gestures";
import { CLIP_LABEL } from "./motion/clipMap";
import { loadMotionFolder } from "./motion/motionFolder";
import { sanitizeCustom, toLightPreset } from "./scene/lighting";
import { toFpsCap } from "./scene/renderBudget";
import { useCameraControl } from "./useCameraControl";
import { useRoomBackground } from "./useRoomBackground";
import { toCameraPreset } from "./scene/camera";
import { useCallback, useEffect, useRef, useState } from "react";
import { getCurrentWindow } from "@tauri-apps/api/window";
import {
  DEFAULT_SHELL_SETTINGS,
  getSettings,
  hiddenPartsOf,
  onSettingsChanged,
  readAvatarModel,
  reportAvatarParts,
  updateSettings,
  type ShellSettings,
} from "../settings/shellSettings";
import {
  AvatarStage,
  EMOTIONS,
  type Emotion,
  type ModelInfo,
  type MotionLoadResult,
} from "./avatarStage";
import { ApprovalBubble, Bubble, ProactiveBubble } from "./Bubble";
import { ContextMenu, type MenuAction } from "./ContextMenu";
import { useWindowKeys } from "../keys/useWindowKeys";
import { applyTheme, bubbleStyleIn, effectiveMotion, themeView } from "../../theme/theme";
import { VoiceArc } from "./VoiceArc";
import { MicIcon } from "../voice/MicIcon";
import {
  onCue,
  sendApprovalAnswer,
  sendProactiveAnswer,
  sendVoiceToggle,
  sendCue,
  type AvatarApproval,
  type AvatarProactive,
  type ProactiveReply,
  type CueState,
} from "./cueChannel";
import { useAvatarBehavior } from "./useAvatarBehavior";
import { HIT_CLASS, useClickThrough } from "./useClickThrough";
import { FloatingPanel } from "./FloatingPanel";
import type { AvatarPanel } from "../panels/panelBoard";
import { cursorCss, hoverCursor, pettingCursor, type HandCursor } from "./touchCursor";
import { GESTURE, GestureTracker } from "./touchGesture";
import { PART_LABEL, STROKEABLE } from "./touchParts";
import type { TouchGesture } from "./touchReactions";

const fileName = (path: string) => path.split(/[\\/]/).pop() ?? path;

const LOCAL_MODEL_URL = "/__avatar/model.vrm";
/** 頭の上にこれだけ(CSS ピクセル)空いていなければ、吹き出しを窓の上に固定する(顔に重なってもよい) */
const BUBBLE_MIN_ROOM = 110;
/** Tauri の窓の中で動いているか(ブラウザには __TAURI_INTERNALS__ が無い) */
const IN_TAURI = "__TAURI_INTERNALS__" in window;
// VRM 1.0 の標準表情(プリセット)。モデルによってはこれ以外に ARKit 由来の表情を大量に持つ
const PRESETS = new Set([
  ...["happy", "angry", "sad", "relaxed", "surprised", "neutral"],
  ...["aa", "ih", "ou", "ee", "oh", "blink", "blinkLeft", "blinkRight"],
  ...["lookUp", "lookDown", "lookLeft", "lookRight"],
]);
const EMOTION_LABEL: Record<Emotion, string> = {
  neutral: "ふつう",
  happy: "うれしい",
  angry: "おこる",
  sad: "かなしい",
  relaxed: "やすらぎ",
  surprised: "おどろき",
};
const GESTURE_LABEL: Record<TouchGesture, string> = {
  tap: "タッチ",
  stroke: "撫で",
  hold: "長押し",
};
const STATE_LABEL: Record<CueState, string> = {
  idle: "待機",
  listening: "聞いている",
  thinking: "考え中",
  speaking: "話し中",
  error: "困り",
};

/** 試験パネルの「ときどきの仕草」のボタン(motion/idleLife.ts の名前と表示名) */
const IDLE_ACTION_BUTTONS: [IdleActionName, string][] = [
  ["hair", "髪を耳に"],
  ["apron", "エプロンを整える"],
  ["refold", "手を組み直す"],
  ["yawn", "あくび"],
  ["stretch", "伸び"],
];

type Status =
  | { kind: "idle" }
  | { kind: "loading"; source: string }
  /** modelPath: 設定画面で選んだモデルならそのパス(衣装の保存のキー)。ドロップや開発用モデルは null */
  | { kind: "ready"; info: ModelInfo; source: string; modelPath: string | null }
  | { kind: "error"; message: string };

export function AvatarApp() {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const pageRef = useRef<HTMLDivElement>(null);
  const stageRef = useRef<AvatarStage | null>(null);
  const audioRef = useRef<HTMLAudioElement>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const [status, setStatus] = useState<Status>({ kind: "idle" });
  const [emotion, setEmotion] = useState<Emotion>("neutral");
  const [weight, setWeight] = useState(1);
  const [text, setText] = useState("こんにちは、センチネルです。今日もよろしくね!");
  const [moraSec, setMoraSec] = useState(0.13);
  const [blink, setBlink] = useState(true);
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const [panelOpen, setPanelOpen] = useState(!IN_TAURI);
  const [shell, setShell] = useState<ShellSettings>(DEFAULT_SHELL_SETTINGS);
  // モーションファイルの読み込み結果(試験パネルに出す。ADR 0121 PR5)
  const [motions, setMotions] = useState<{ loaded: MotionLoadResult[]; problems: string[] }>({
    loaded: [],
    problems: [],
  });

  const getStage = useCallback(() => stageRef.current, []);
  const getCanvas = useCallback(() => canvasRef.current, []);
  const behavior = useAvatarBehavior(getStage, {
    bubble: shell.avatarBubble,
    bubbleSeconds: shell.avatarBubbleSeconds,
    emotionStrength: shell.avatarEmotionStrength,
    sleepMinutes: shell.avatarSleepMinutes,
    touchVoice: shell.avatarTouchVoice,
    touchLlm: shell.avatarTouchLlm,
    gestureLevel: toGestureLevel(shell.avatarGestureLevel),
  });
  // 左ボタンの押し方の見分け(押してから離すまで)。押している間はクリック透過を止める
  const gestureRef = useRef(new GestureTracker());
  const tapTimer = useRef<number | undefined>(undefined);
  // カメラ(ADR 0122 PR2): ホイールで寄る・Ctrl+左ドラッグで回す・メニューで構図を選ぶ
  const camera = useCameraControl(getStage, getCanvas, shell, {
    inTauri: IN_TAURI,
    ready: status.kind === "ready",
  });
  // 背景(ADR 0122 PR3): 透明モード / 部屋モード。部屋モードではクリック透過しない
  const room = useRoomBackground(getStage, shell, {
    inTauri: IN_TAURI,
    ready: status.kind === "ready",
  });
  const inRoom = room.mode === "room";
  // 撫でている間・カメラを回している間は、クリック透過に切り替えない(マウスを見失わないように)
  const isRotating = camera.isRotating;
  const holding = useCallback(() => gestureRef.current.active || isRotating(), [isRotating]);
  useEffect(() => () => window.clearTimeout(tapTimer.current), []);
  // 手のカーソル(touchCursor.ts)。再描画を起こさないよう、キャンバスの style を直接替える
  const lastHover = useRef(0);
  const setHand = useCallback((kind: HandCursor) => {
    if (canvasRef.current) canvasRef.current.style.cursor = cursorCss(kind);
  }, []);
  useClickThrough(getStage, getCanvas, {
    active: IN_TAURI,
    holding,
    // モデルが無いとき・試験パネルを開いているときは、窓全体でクリックを受ける
    // 部屋モードは窓の四角全体が見えているので、透過しない(見えているのに触れない窓にしない)
    enabled: shell.avatarClickThrough && status.kind === "ready" && !panelOpen && !inRoom,
  });
  useEffect(() => {
    if (stageRef.current) stageRef.current.followCursor = shell.avatarFollowCursor;
  }, [shell.avatarFollowCursor]);
  useEffect(() => {
    // 待機ポーズ(ADR 0121)。知らない値は「手を前で組む」にする
    if (stageRef.current)
      stageRef.current.idlePose = shell.avatarIdlePose === "down" ? "down" : "folded";
  }, [shell.avatarIdlePose]);
  useEffect(() => {
    if (stageRef.current) stageRef.current.idleActionsEnabled = shell.avatarIdleActions;
  }, [shell.avatarIdleActions]);
  // 舞台(ADR 0122): 照明・足元の影・FPS の上限。知らない値は読み替えてから当てる
  useEffect(() => {
    stageRef.current?.setLighting(
      toLightPreset(shell.avatarLightPreset),
      sanitizeCustom(shell.avatarLightCustom),
    );
  }, [shell.avatarLightPreset, shell.avatarLightCustom]);
  useEffect(() => {
    if (stageRef.current) stageRef.current.groundShadow = shell.avatarGroundShadow;
  }, [shell.avatarGroundShadow]);
  useEffect(() => {
    if (stageRef.current) stageRef.current.fpsCap = toFpsCap(shell.avatarFpsCap);
  }, [shell.avatarFpsCap]);
  // テーマ(ADR 0128 PR2): <html> に印を付け、吹き出しの見た目と足元の声の輪の色を合わせる。
  // 輪は three.js で描くので CSS の変数を直接使えない。印を付けた後に --accent・--warn を読んで渡す
  const theme = themeView(shell, window.location.search);
  const bubbleStyle = bubbleStyleIn(theme, shell.avatarBubbleStyle);
  const ringSync = useRef<(stage: AvatarStage) => void>(() => {});
  useEffect(() => {
    const root = document.documentElement;
    applyTheme(root, { theme: theme.theme, color: theme.color, motion: theme.motion });
    root.dataset.avatarBubble = bubbleStyle;
    const css = getComputedStyle(root);
    const accent = css.getPropertyValue("--accent").trim() || "#4cc9c6";
    const warn = css.getPropertyValue("--warn").trim() || "#e8ae52";
    const motion = effectiveMotion(theme.motion);
    // 舞台はこの後の useEffect で作られるので、作ったときにも当てられるよう覚えておく
    const ringOn = shell.avatarVoiceRing;
    ringSync.current = (stage) => {
      stage.setVoiceRingStyle(accent, warn, motion);
      stage.voiceRingOn = ringOn;
    };
    if (stageRef.current) ringSync.current(stageRef.current);
  }, [theme.theme, theme.color, theme.motion, bubbleStyle, shell.avatarVoiceRing]);
  // 試験パネルの「描画」: 開いている間だけ 1 秒ごとに FPS などを読む
  // 待っている承認(ADR 0123)。チャット窓から届き、答えたり時間切れになったら null が届く
  const [approval, setApproval] = useState<AvatarApproval | null>(null);
  useEffect(() => onCue((cue) => cue.kind === "approval" && setApproval(cue.approval)), []);
  // エヴァからの声かけ(ADR 0124)。答える・話しかける・しばらくたつと null が届く
  const [proactive, setProactive] = useState<AvatarProactive | null>(null);
  useEffect(() => onCue((cue) => cue.kind === "proactive" && setProactive(cue.proactive)), []);
  // 浮かぶパネル(ADR 0128 PR4)。調べもの・道具の結果・タイマーのうち、チャット窓が決めた1枚
  const [panel, setPanel] = useState<AvatarPanel | null>(null);
  useEffect(() => onCue((cue) => cue.kind === "panel" && setPanel(cue.panel)), []);
  // マイクで聞いている様子(声で話す。ADR 0125)。足もとに小さな印と音量を出す
  const [mic, setMic] = useState<{ state: string; level: number }>({ state: "idle", level: 0 });
  useEffect(
    () => onCue((cue) => cue.kind === "mic" && setMic({ state: cue.state, level: cue.level })),
    [],
  );
  // 足元の声の輪は、聞いている間マイクの音量で伸びる(ADR 0128 PR2)
  useEffect(() => {
    if (stageRef.current) stageRef.current.micLevel = mic.state === "listening" ? mic.level : 0;
  }, [mic]);

  const [renderStats, setRenderStats] = useState<AvatarStage["stats"] | null>(null);
  useEffect(() => {
    if (!panelOpen) return;
    const id = window.setInterval(() => setRenderStats(stageRef.current?.stats ?? null), 1000);
    return () => window.clearInterval(id);
  }, [panelOpen]);
  // モーションフォルダ(歯車の「モーションフォルダ」)が変わったら読み直す。
  // モデルより先に読み終えても、舞台が覚えておいてモデルを読んだときに当てる
  useEffect(() => {
    let cancelled = false;
    loadMotionFolder(IN_TAURI)
      .then(async ({ sources, plan }) => {
        const loaded = (await stageRef.current?.setMotions(sources)) ?? [];
        if (!cancelled) setMotions({ loaded, problems: plan?.problems ?? [] });
      })
      .catch((e: unknown) => {
        if (!cancelled) setMotions({ loaded: [], problems: [String(e)] });
      });
    return () => {
      cancelled = true;
    };
  }, [shell.avatarMotionDir]);

  const load = useCallback(async (url: string, source: string, modelPath: string | null = null) => {
    const stage = stageRef.current;
    if (!stage) return;
    setStatus({ kind: "loading", source });
    try {
      const info = await stage.load(url);
      setStatus({ kind: "ready", info, source, modelPath });
    } catch (e) {
      setStatus({ kind: "error", message: e instanceof Error ? e.message : String(e) });
    }
  }, []);

  useEffect(() => {
    const stage = new AvatarStage(canvasRef.current!);
    // 吹き出しは頭のてっぺんの上に出す。カメラで寄ったり回したりすると頭の位置が変わるので、
    // 舞台から画面上の高さを聞いて CSS の変数に入れる(再描画を起こさないよう、style を直接書く)。
    // 頭が窓の上端に近すぎて吹き出しが入らないときは、これまでどおり窓の上に固定する
    stage.onHeadTop = (y) => {
      const page = pageRef.current;
      if (!page) return;
      page.style.setProperty("--avatar-head-top", `${Math.round(y)}px`);
      page.classList.toggle("bubble-pinned", y < BUBBLE_MIN_ROOM);
    };
    stageRef.current = stage;
    // テーマの色・声の輪のオンオフを、作った舞台にも当てる(上の useEffect は舞台より先に走るため)
    ringSync.current(stage);
    if (import.meta.env.DEV) {
      (window as Window & { __avatarStage?: AvatarStage }).__avatarStage = stage;
    }
    let cancelled = false;
    let unlisten: (() => void) | undefined;

    // 開発サーバーにローカルモデル(.env.local)が設定されていれば読む
    const loadDevModel = () =>
      fetch(LOCAL_MODEL_URL, { method: "HEAD" })
        .then((r) => {
          if (r.ok && !cancelled) void load(LOCAL_MODEL_URL, "SENTINEL_AVATAR_VRM");
        })
        .catch(() => {});

    // 設定画面で選んだモデルを読む。配布版でも動くよう、ファイルは Rust に読んでもらう
    const loadConfiguredModel = async (path: string) => {
      const bytes = await readAvatarModel();
      if (cancelled) return;
      const url = URL.createObjectURL(new Blob([bytes]));
      await load(url, fileName(path), path);
      URL.revokeObjectURL(url);
    };

    if (IN_TAURI) {
      // 設定のモデルが変わったときだけ読み直す(表示・最前面の変更では読み直さない)
      let current: string | null | undefined;
      const sync = (path: string | null) => {
        if (path === current) return;
        current = path;
        if (path) {
          loadConfiguredModel(path).catch((e: unknown) =>
            setStatus({ kind: "error", message: String(e) }),
          );
        } else {
          void loadDevModel();
        }
      };
      getSettings()
        .then((s) => {
          setShell(s);
          sync(s.avatarModelPath);
        })
        .catch(() => void loadDevModel());
      void onSettingsChanged((s) => {
        setShell(s);
        sync(s.avatarModelPath);
      }).then((u) => {
        if (cancelled) u();
        else unlisten = u;
      });
    } else {
      void loadDevModel();
    }

    return () => {
      cancelled = true;
      unlisten?.();
      stage.dispose();
      stageRef.current = null;
    };
  }, [load]);

  // 衣装: 読み込んだモデルの部位を設定画面へ知らせる(設定で選んだモデルのときだけ。
  // ドロップしたモデルはパスが分からず、隠した部位を保存できないため)
  useEffect(() => {
    if (!IN_TAURI || status.kind !== "ready" || !status.modelPath) return;
    reportAvatarParts({ modelPath: status.modelPath, parts: status.info.parts }).catch(() => {});
  }, [status]);

  // 衣装: 設定の「隠す部位」をモデルへ当てる。読み込み直後と、設定画面で切り替えたときに走る
  useEffect(() => {
    if (status.kind !== "ready") return;
    stageRef.current?.setHiddenParts(hiddenPartsOf(shell, status.modelPath));
  }, [status, shell]);

  useEffect(() => {
    // 背景の透明化は html/body に掛けないと効かないので、ルート要素に印を付ける
    document.documentElement.classList.toggle("avatar-desktop", IN_TAURI);
  }, []);

  useEffect(() => stageRef.current?.setEmotion(emotion, weight), [emotion, weight]);
  useEffect(() => {
    if (stageRef.current) stageRef.current.blinkEnabled = blink;
  }, [blink]);

  /**
   * 左ボタンを押した。押した瞬間には窓を動かさず、押し方を見てから決める(touchGesture.ts):
   *   - 少し動かした(頭・髪なら大きく動かした)→ 窓ごと移動(枠なし窓にはタイトルバーが無いため)
   *   - 頭・髪の上で小さく往復 → 撫で
   *   - すぐ離した → タッチ(ダブルクリックと見分けるため少し待ってから)
   *   - 長く押した → 長押し
   * どこを触ったかは、押した瞬間にレイキャストで決める(touchParts.ts)
   */
  const onCanvasMouseDown = (e: React.MouseEvent) => {
    if (e.button !== 0) return;
    // Ctrl+左ドラッグはカメラを回す(撫でる・窓を動かすとは分ける)
    if (camera.startRotate(e)) return;
    // 2回目の押下はダブルクリック(調整パネル)。1回目のタッチは出さない
    if (e.detail >= 2) {
      window.clearTimeout(tapTimer.current);
      gestureRef.current.cancel();
      return;
    }
    const stage = stageRef.current;
    const canvas = canvasRef.current;
    if (!stage || !canvas || status.kind !== "ready" || !shell.avatarTouch) {
      // モデルが無いとき・触れ合いをオフにしたときは、これまでどおり押したらすぐ窓を動かす
      setHand("default");
      behavior.touch();
      if (IN_TAURI) void getCurrentWindow().startDragging();
      return;
    }
    const rect = canvas.getBoundingClientRect();
    // 部屋モードで体の外(背景)を押したら、窓を動かす(触れたことにはしない)
    if (inRoom && !stage.hoverPart(e.clientX - rect.left, e.clientY - rect.top)) {
      setHand("grabbing");
      if (IN_TAURI) void getCurrentWindow().startDragging();
      return;
    }
    const part = stage.pickPart(e.clientX - rect.left, e.clientY - rect.top);
    const g = gestureRef.current;
    g.start(e.clientX, e.clientY, performance.now(), STROKEABLE.has(part));
    setHand(hoverCursor(part));

    // 押している間の動きは窓全体で見る(撫でる手が体の外へはみ出しても追えるように)
    const cleanup = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    const onMove = (ev: MouseEvent) => {
      const step = g.move(ev.clientX, ev.clientY);
      if (step.kind === "drag") {
        // 窓の移動が始まると OS がマウスを持っていき、mouseup が届かないことがあるので、ここで終える
        cleanup();
        stage.setPetting(false);
        setHand("grabbing");
        behavior.touch();
        if (IN_TAURI) void getCurrentWindow().startDragging();
      } else if (step.kind === "stroke") {
        // 往復ごとに手のひらの傾きを入れ替え、撫でている動きに見せる
        setHand(pettingCursor(step.strokes));
        behavior.touched(part, "stroking");
      }
    };
    const onUp = (ev: MouseEvent) => {
      if (ev.button !== 0) return;
      cleanup();
      setHand(hoverCursor(part));
      const end = g.end(performance.now());
      if (end.kind === "tap") {
        window.clearTimeout(tapTimer.current);
        tapTimer.current = window.setTimeout(
          () => behavior.touched(part, "tap"),
          GESTURE.DOUBLE_MS,
        );
      } else if (end.kind === "stroke-end") {
        behavior.touched(part, "stroke", { strokes: end.strokes, heldMs: end.heldMs });
      } else if (end.kind === "hold") {
        behavior.touched(part, "hold", { strokes: 0, heldMs: end.heldMs });
      } else {
        stage.setPetting(false);
      }
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  /**
   * マウスを乗せているだけのとき、部位に合わせて手のカーソルを替える(頭・髪は手のひら、ほかは指)。
   * 押している最中は上の押し方の見分けが替えるので、ここでは何もしない。
   * 光線の計算は重めなので 80 ミリ秒に1回だけ調べる
   */
  const onCanvasMouseMove = (e: React.MouseEvent) => {
    const stage = stageRef.current;
    const canvas = canvasRef.current;
    if (!stage || !canvas || status.kind !== "ready" || !shell.avatarTouch) {
      setHand("default");
      return;
    }
    if (gestureRef.current.active || e.timeStamp - lastHover.current < 80) return;
    lastHover.current = e.timeStamp;
    const rect = canvas.getBoundingClientRect();
    setHand(hoverCursor(stage.hoverPart(e.clientX - rect.left, e.clientY - rect.top)));
  };

  const openChat = () => {
    if (!IN_TAURI) return;
    void import("@tauri-apps/api/core").then(({ invoke }) => invoke("show_chat"));
  };

  // 声かけへの答え。「返事する」はチャットを開いて入力欄へ(答えはチャット窓が受け取る)
  const answerProactive = (answer: ProactiveReply) => {
    setProactive(null);
    if (answer.action === "reply") openChat();
    sendProactiveAnswer(answer);
  };

  // 右クリックメニュー(ContextMenu.tsx)。開いている位置を持ち、null なら閉じている
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const closeMenu = useCallback(() => setMenu(null), []);
  const onCanvasContextMenu = (e: React.MouseEvent) => {
    // ブラウザ標準のメニュー(戻る・検証など)は出さず、アバター用のメニューを出す。
    // ブラウザで試すとき(Tauri の外)は選んでも何もできないので出さない
    e.preventDefault();
    if (!IN_TAURI || status.kind !== "ready") return;
    behavior.touch(); // 触ったら起きる
    setMenu({ x: e.clientX, y: e.clientY });
  };
  // 選んだ動きは Rust 側(main.rs の avatar_menu)が、トレイやボタンにある既存の処理で行う
  const onMenuSelect = (action: MenuAction) => {
    // カメラの項目はこの窓の中で済む(Rust へは送らない)
    if (action === "camera-reset") return camera.resetView();
    // 声で話す: チャット窓がコアへ取り次ぐ(この窓はコアへの接続権限を持たない)
    if (action === "voice") return sendVoiceToggle();
    if (action === "background-transparent" || action === "background-room") {
      // 設定に書く。Rust が窓の大きさをそのモードで覚えた大きさに替え、全窓へ知らせる
      void updateSettings({
        ...shell,
        avatarBackgroundMode: action === "background-room" ? "room" : "transparent",
      }).catch((e: unknown) => console.warn("背景を切り替えられませんでした:", e));
      return;
    }
    if (action.startsWith("camera-")) {
      return camera.choosePreset(toCameraPreset(action.slice("camera-".length)));
    }
    void import("@tauri-apps/api/core").then(({ invoke }) => invoke("avatar_menu", { action }));
  };

  // 窓の中のキー(ADR 0126 PR4。アバターをクリックしてから)。表は keys/keymap.ts
  useWindowKeys("avatar", {
    "camera-full": () => onMenuSelect("camera-full"),
    "camera-bust": () => onMenuSelect("camera-bust"),
    "camera-face": () => onMenuSelect("camera-face"),
    "camera-reset": () => onMenuSelect("camera-reset"),
    // 歯車とキー一覧はチャット窓で開く(この窓は小さい)。Rust が窓を出して知らせる
    settings: () => IN_TAURI && onMenuSelect("settings"),
    help: () => IN_TAURI && onMenuSelect("keys"),
  });

  const onDrop = (e: React.DragEvent) => {
    e.preventDefault();
    const file = e.dataTransfer.files[0];
    if (file) void load(URL.createObjectURL(file), file.name);
  };

  const onPickModel = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) void load(URL.createObjectURL(file), file.name);
  };

  const onPickAudio = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) setAudioUrl(URL.createObjectURL(file));
  };

  // 音声を再生しながら、その音量で口を動かす
  const onAudioPlay = () => {
    const el = audioRef.current;
    const stage = stageRef.current;
    if (!el || !stage) return;
    if (!audioCtxRef.current) {
      // AudioContext はユーザー操作の後でないと音が出ない(自動再生の制限)ので、ここで作る
      const ctx = new AudioContext();
      const src = ctx.createMediaElementSource(el);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;
      src.connect(analyser);
      analyser.connect(ctx.destination);
      audioCtxRef.current = ctx;
      analyserRef.current = analyser;
    }
    void audioCtxRef.current.resume();
    stage.attachAudio(analyserRef.current);
  };

  return (
    <div
      ref={pageRef}
      className={`avatar-page${panelOpen ? "" : " panel-closed"}${inRoom ? " avatar-room" : ""}`}
      onDragOver={(e) => e.preventDefault()}
      onDrop={onDrop}
    >
      <canvas
        ref={canvasRef}
        className="avatar-canvas"
        onMouseDown={onCanvasMouseDown}
        onMouseMove={onCanvasMouseMove}
        onMouseLeave={() => setHand("default")}
        onDoubleClick={() => IN_TAURI && setPanelOpen((v) => !v)}
        onContextMenu={onCanvasContextMenu}
      />
      {menu && (
        <ContextMenu
          x={menu.x}
          y={menu.y}
          onSelect={onMenuSelect}
          onClose={closeMenu}
          backgroundMode={room.mode}
        />
      )}
      {/* 部屋モードは右下の角をつまんで大きさを変えられる(大きさはモードごとに Rust が覚える) */}
      {inRoom && IN_TAURI && (
        <div
          className={`avatar-resize-grip ${HIT_CLASS}`}
          aria-label="窓の大きさを変える"
          onMouseDown={(e) => {
            if (e.button !== 0) return;
            e.preventDefault();
            void getCurrentWindow().startResizeDragging("SouthEast");
          }}
        />
      )}
      {status.kind === "ready" &&
        (approval ? (
          <ApprovalBubble approval={approval} onAnswer={sendApprovalAnswer} />
        ) : proactive ? (
          <ProactiveBubble proactive={proactive} onAnswer={answerProactive} />
        ) : (
          <Bubble view={behavior.bubble} onOpenChat={IN_TAURI ? openChat : undefined} />
        ))}
      {/* 顔・胸から上の構図では足元の輪が写らないので、窓の下のふちに細い弧を出す(ADR 0128 PR2) */}
      {status.kind === "ready" &&
        shell.avatarVoiceRing &&
        toCameraPreset(shell.avatarCameraPreset) !== "full" && (
          <VoiceArc state={behavior.state} level={mic.state === "listening" ? mic.level : 0} />
        )}
      {/* 浮かぶパネル(ADR 0128 PR4)。歯車「見た目 → 浮かぶパネルを出す」でオフにできる */}
      {status.kind === "ready" && shell.avatarPanels && <FloatingPanel panel={panel} />}
      {status.kind === "ready" && mic.state !== "idle" && (
        <div className="avatar-mic" role="status">
          <MicIcon size={14} />
          {mic.state === "listening" ? (
            <span className="avatar-mic__bar">
              <span style={{ width: `${Math.round(mic.level * 100)}%` }} />
            </span>
          ) : (
            <span>文字にしています…</span>
          )}
        </div>
      )}
      {status.kind !== "ready" && (
        <div className="avatar-overlay">
          {status.kind === "loading" && <p>読み込み中… {status.source}</p>}
          {status.kind === "error" && (
            <p className="avatar-error">読み込み失敗: {status.message}</p>
          )}
          {status.kind === "idle" && (
            <p>
              .vrm ファイルをここへドロップ
              <br />
              <small>
                {IN_TAURI
                  ? "(メイン窓の右上の歯車 → 設定でモデルを選ぶと、次から自動で読みます)"
                  : "(app/.env.local に SENTINEL_AVATAR_VRM を書くと自動で読みます)"}
              </small>
            </p>
          )}
        </div>
      )}

      {panelOpen && (
        <aside className={`avatar-panel ${HIT_CLASS}`}>
          <section>
            <h2>モデル</h2>
            {status.kind === "ready" ? (
              <dl>
                <dt>名前</dt>
                <dd>{status.info.title}</dd>
                <dt>作者</dt>
                <dd>{status.info.author}</dd>
                <dt>VRM</dt>
                <dd>{status.info.specVersion}</dd>
                <dt>表情</dt>
                <dd className="avatar-small">
                  {status.info.expressions.length} 個(
                  {status.info.expressions.filter((n) => PRESETS.has(n)).join(" ")} ほか)
                </dd>
              </dl>
            ) : (
              <p className="avatar-small">未読み込み</p>
            )}
            <input type="file" accept=".vrm" onChange={onPickModel} />
          </section>

          <section>
            <h2>触れ合い</h2>
            <p className="avatar-small">
              {behavior.lastTouch
                ? `最後に触れた: ${PART_LABEL[behavior.lastTouch.part]}・${GESTURE_LABEL[behavior.lastTouch.gesture]}`
                : "体を左クリック(タッチ)・頭の上で小さく往復(撫で)で試せます"}
            </p>
          </section>

          <section>
            <h2>状態(いま: {behavior.state})</h2>
            <div className="avatar-buttons">
              {(Object.keys(STATE_LABEL) as (keyof typeof STATE_LABEL)[]).map((st) => (
                <button
                  key={st}
                  className={st === behavior.state ? "on" : ""}
                  onClick={() =>
                    sendCue(
                      st === "error"
                        ? { kind: "state", state: st, detail: "(試験)LLM に接続できません。" }
                        : { kind: "state", state: st },
                    )
                  }
                >
                  {STATE_LABEL[st]}
                </button>
              ))}
              <button onClick={() => behavior.sleepNow()}>居眠り</button>
              {/* 気分(疑似感情)の試験。待機中だけ見た目が変わる。次の気分の知らせ(1分ごと)で戻る */}
              <button
                onClick={() =>
                  sendCue({ kind: "mood", avatar: "drowsy", face: "neutral", strength: 0 })
                }
              >
                うとうと
              </button>
              <button
                onClick={() =>
                  sendCue({ kind: "mood", avatar: "excited", face: "joy", strength: 0.4 })
                }
              >
                高揚
              </button>
              <button
                onClick={() =>
                  sendCue({ kind: "mood", avatar: null, face: "sorrow", strength: 0.4 })
                }
              >
                寂しげ
              </button>
              <button
                onClick={() =>
                  sendCue({ kind: "bubble", text: "お呼びでしょうか、マスター。", final: true })
                }
              >
                吹き出し
              </button>
              <button onClick={() => sendCue({ kind: "nod" })}>うなずき</button>
            </div>
          </section>

          {/* 会話の仕草(ADR 0121 PR3)。量と間隔を無視して必ず出す */}
          <section>
            <h2>会話の仕草</h2>
            <div className="avatar-buttons">
              {GESTURE_NAMES.map((name) => (
                <button
                  key={name}
                  onClick={() => sendCue({ kind: "gesture", gesture: name, source: "test" })}
                >
                  {MOTION_LABEL[name]}
                </button>
              ))}
            </div>
          </section>

          {/* モーションフォルダから読んだファイル(ADR 0121 PR5)。読めなかったものは理由も出す */}
          {(motions.loaded.length > 0 || motions.problems.length > 0) && (
            <section>
              <h2>モーションファイル</h2>
              <ul className="avatar-motions">
                {motions.loaded.map((m) => (
                  <li key={m.name}>
                    {CLIP_LABEL[m.name]}: {m.file}
                    {m.error ? ` (読めません: ${m.error})` : ""}
                  </li>
                ))}
                {motions.problems.map((p) => (
                  <li key={p}>⚠ {p}</li>
                ))}
              </ul>
            </section>
          )}

          {/* 描画の重さ(ADR 0122)。照明や背景を変えたときに、重くなっていないか目で確かめる */}
          <section>
            <h2>描画</h2>
            {renderStats ? (
              <dl>
                <dt>いまの FPS</dt>
                <dd>
                  {renderStats.fps.toFixed(1)}(上限 {renderStats.cap})
                </dd>
                <dt>1 フレームの計算</dt>
                <dd>{renderStats.calcMs.toFixed(2)} ms(TypeScript)</dd>
                <dt>描く命令</dt>
                <dd>{renderStats.drawMs.toFixed(2)} ms(GPU へ渡すまで)</dd>
                <dt>三角形</dt>
                <dd>{renderStats.triangles.toLocaleString()}</dd>
                <dt>テクスチャ</dt>
                <dd>{renderStats.textures}</dd>
                <dt>形(ジオメトリ)</dt>
                <dd>{renderStats.geometries}</dd>
              </dl>
            ) : (
              <p className="avatar-small">計測中…</p>
            )}
            {room.error && <p className="avatar-small avatar-error">{room.error}</p>}
          </section>

          {/* 待機中のときどきの仕草を、間隔を待たずに試す(ADR 0121 PR2。手の位置の調整用) */}
          <section>
            <h2>ときどきの仕草</h2>
            <div className="avatar-buttons">
              {IDLE_ACTION_BUTTONS.map(([name, label]) => (
                <button key={name} onClick={() => stageRef.current?.playIdleAction(name)}>
                  {label}
                </button>
              ))}
            </div>
          </section>

          <section>
            <h2>表情</h2>
            <div className="avatar-buttons">
              {EMOTIONS.map((e) => (
                <button key={e} className={e === emotion ? "on" : ""} onClick={() => setEmotion(e)}>
                  {EMOTION_LABEL[e]}
                </button>
              ))}
            </div>
            <label>
              強さ {weight.toFixed(2)}
              <input
                type="range"
                min={0}
                max={1}
                step={0.05}
                value={weight}
                onChange={(e) => setWeight(Number(e.target.value))}
              />
            </label>
            <label className="avatar-check">
              <input type="checkbox" checked={blink} onChange={(e) => setBlink(e.target.checked)} />
              自動まばたき
            </label>
          </section>

          <section>
            <h2>口パク(文字から)</h2>
            <textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} />
            <label>
              1拍 {moraSec.toFixed(2)} 秒
              <input
                type="range"
                min={0.06}
                max={0.3}
                step={0.01}
                value={moraSec}
                onChange={(e) => setMoraSec(Number(e.target.value))}
              />
            </label>
            <button onClick={() => stageRef.current?.speak(text, moraSec)}>話す</button>
          </section>

          <section>
            <h2>口パク(音声の大きさから)</h2>
            <input type="file" accept="audio/*" onChange={onPickAudio} />
            {audioUrl && (
              <audio
                ref={audioRef}
                src={audioUrl}
                controls
                onPlay={onAudioPlay}
                onPause={() => stageRef.current?.attachAudio(null)}
                onEnded={() => stageRef.current?.attachAudio(null)}
              />
            )}
          </section>
        </aside>
      )}
    </div>
  );
}
