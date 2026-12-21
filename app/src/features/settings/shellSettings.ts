/**
 * シェル(Tauri)側の設定の読み書き。保存と窓への反映は Rust(src-tauri/src/settings.rs)が受け持つ。
 * ブラウザ開発では Tauri が無いので、設定は読めない(null)。
 */
import { useCallback, useEffect, useState } from "react";
import shellDefaults from "./shellDefaults.json";

export type ShellSettings = {
  avatarVisible: boolean;
  avatarAlwaysOnTop: boolean;
  avatarModelPath: string | null;
  /** 体以外の透明な部分のクリックを下のアプリへ通す */
  avatarClickThrough: boolean;
  /** 頭の上に吹き出しを出す */
  avatarBubble: boolean;
  /** 話し終えてから吹き出しが消えるまでの秒数 */
  avatarBubbleSeconds: number;
  /** マウスカーソルを目で追う */
  avatarFollowCursor: boolean;
  /** 表情の強さ 0〜1 */
  avatarEmotionStrength: number;
  /** 何分操作が無いと居眠りするか。0 で居眠りしない */
  avatarSleepMinutes: number;
  /** アバターに触れる(つつく・撫でる)。オフなら左クリックは窓の移動だけ */
  avatarTouch: boolean;
  /** 触れたときのセリフを読み上げる(声の設定がオンのときだけ) */
  avatarTouchVoice: boolean;
  /** 触れたときに、ときどき LLM に一言を作らせる */
  avatarTouchLlm: boolean;
  /**
   * 待機ポーズ: "folded"(手を前で組む)/ "down"(腕を下ろす)。ADR 0121。
   * JSON から型を作っているので string のまま持ち、使う側(AvatarApp)で読み替える
   */
  avatarIdlePose: string;
  /** 待機中のときどきの仕草(髪を耳にかける・エプロンを整える・あくびなど)を出す */
  avatarIdleActions: boolean;
  /** 会話の仕草の量: "none" / "low"(控えめ)/ "normal" / "high"。使う側で toGestureLevel で読み替える */
  avatarGestureLevel: string;
  /** モーションファイル(.vrma・.fbx)のフォルダ。null なら手続きの仕草だけ(ADR 0121 PR5) */
  avatarMotionDir: string | null;
  /** 起動時とホットキーでチャットを開くとき、アバターの横に出す */
  chatBesideAvatar: boolean;
  /** アバター窓とチャット窓を一緒に動かす(どちらを動かしても、もう片方が付いてくる) */
  windowsMoveTogether: boolean;
  /** 衣装: モデルのパスごとに、隠している部位(マテリアル名)。何も隠していないモデルは載らない */
  avatarHiddenParts: Record<string, string[]>;
  /**
   * 照明(ADR 0122): "auto"(時計に合わせる)/ "morning" / "day" / "evening" / "night" / "custom"。
   * 使う側で toLightPreset(avatar/scene/lighting.ts)で読み替える
   */
  avatarLightPreset: string;
  /** 照明を「自分で調整」にしたときの値(lighting.ts の LightCustom と同じ形) */
  avatarLightCustom: {
    keyIntensity: number;
    keyAzimuth: number;
    keyElevation: number;
    keyKelvin: number;
    ambientIntensity: number;
  };
  /** 足元に丸い影を出す */
  avatarGroundShadow: boolean;
  /** アバター窓の FPS の上限(24 / 30 / 45 / 60)。使う側で toFpsCap で読み替える */
  avatarFpsCap: number;
  /** カメラの構図: "full"(全身)/ "bust"(バストアップ)/ "face"(顔)。使う側で toCameraPreset で読み替える */
  avatarCameraPreset: string;
  /** 構図からの見る向き(avatar/scene/camera.ts の CameraView と同じ形)。使う側で clampView で収める */
  avatarCameraView: { yaw: number; pitch: number; zoom: number };
  /** 背景: "transparent"(透明モード)/ "room"(部屋モード)。使う側で toBackgroundMode で読み替える */
  avatarBackgroundMode: string;
  /** 部屋の中身: "solid" / "gradient" / "image" / "hdri" / "glb"。使う側で toRoomKind で読み替える */
  avatarRoomKind: string;
  /** 単色・グラデーションの色("#rrggbb" を 2 つ。上・下) */
  avatarRoomColors: string[];
  /** 背景のファイル(画像・HDRI・glTF。git の外)。null ならまだ選んでいない */
  avatarRoomFile: string | null;
  /** 起動画面(ADR 0127)を出す。オフなら起動してすぐアバターとチャットを出す */
  startupSplash: boolean;
  /** 画面のテーマ(ADR 0128): "hud" / "classic"。使う側で theme/theme.ts の toTheme で読み替える */
  uiTheme: string;
  /** HUD の線と光の色: "cyan" / "amber" / "white"。使う側で toHudColor で読み替える */
  hudColor: string;
  /** HUD の動き: "normal" / "low" / "off"。使う側で toHudMotion で読み替える */
  hudMotion: string;
  /** アバターの吹き出しとメニュー: "hud" / "paper"(白い紙)。HUD テーマのときだけ効く。toBubbleStyle で読み替える */
  avatarBubbleStyle: string;
  /** アバターの足元に声の輪を出す(ADR 0128 PR2) */
  avatarVoiceRing: boolean;
  /** チャット窓の上の帯に PC の様子のリングを出す(ADR 0128 PR3)。オンの間だけコアに聞きに行く */
  vitalsVisible: boolean;
  /** アバター窓の浮かぶパネル(調べもの・道具の結果・タイマー。ADR 0128 PR4)を出す */
  avatarPanels: boolean;
  /** どこでも効くキー(ADR 0126)。空文字はオフ。変えるのは setHotkey だけ(hotkeys.ts) */
  hotkeys: { chat: string; voice: string; avatar: string };
};

/**
 * 既定値。Rust 側(src-tauri/src/settings.rs の Default)が正で、shellDefaults.json はその写し。
 * Rust の値を変えたら JSON も直す(食い違うと cargo test の frontend_defaults_match が落ちる)。
 * Tauri では起動直後に Rust から本当の設定が届くまでの仮の値、ブラウザ開発ではこれで動く。
 * 項目が足りないと、ここで型の検査に落ちる
 */
export const DEFAULT_SHELL_SETTINGS: ShellSettings = shellDefaults;

/** そのモデルで隠している部位。設定に無ければ空(=全部表示) */
export function hiddenPartsOf(settings: ShellSettings, modelPath: string | null): string[] {
  if (!modelPath) return [];
  return settings.avatarHiddenParts[modelPath] ?? [];
}

export const isTauri = () => "__TAURI_INTERNALS__" in window;

export async function getSettings(): Promise<ShellSettings> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<ShellSettings>("get_settings");
}

export async function updateSettings(settings: ShellSettings): Promise<ShellSettings> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<ShellSettings>("update_settings", { settings });
}

/** 設定が変わったら呼ばれる(どの窓で変えても、トレイから変えても届く)。戻り値で購読をやめる */
export async function onSettingsChanged(cb: (s: ShellSettings) => void): Promise<() => void> {
  const { listen } = await import("@tauri-apps/api/event");
  return listen<ShellSettings>("settings://changed", (e) => cb(e.payload));
}

/** 設定済みのモデルファイルの中身。Rust はバイト列のまま返すので ArrayBuffer で届く */
export async function readAvatarModel(): Promise<ArrayBuffer> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<ArrayBuffer>("read_avatar_model");
}

/** いまアバター窓が表示しているモデルの部位(src-tauri/src/outfit.rs) */
export type AvatarParts = { modelPath: string; parts: string[] };

/** アバター窓 → Rust: 読み込んだモデルの部位を知らせる */
export async function reportAvatarParts(parts: AvatarParts): Promise<void> {
  const { invoke } = await import("@tauri-apps/api/core");
  await invoke("report_avatar_parts", { parts });
}

/** 設定画面 → Rust: 今わかっている部位の一覧(まだモデルを読んでいなければ null) */
export async function getAvatarParts(): Promise<AvatarParts | null> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<AvatarParts | null>("get_avatar_parts");
}

/** 部位の一覧が届いたら呼ばれる(アバター窓がモデルを読み直したとき)。戻り値で購読をやめる */
export async function onAvatarParts(cb: (p: AvatarParts) => void): Promise<() => void> {
  const { listen } = await import("@tauri-apps/api/event");
  return listen<AvatarParts>("avatar://parts", (e) => cb(e.payload));
}

/** 実際に登録できた「声で話す」キー(Alt+Q が他のアプリに取られていれば代わりのキー)。無ければ null */
export async function getVoiceHotkey(): Promise<string | null> {
  const { getHotkeys } = await import("./hotkeys");
  return (await getHotkeys()).find((h) => h.action === "voice")?.active ?? null;
}

/** モーションフォルダの一覧(src-tauri/src/motions.rs)。フォルダが未設定なら null */
export type MotionFolder = { dir: string; files: string[]; mapping: string | null };

export async function listAvatarMotions(): Promise<MotionFolder | null> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<MotionFolder | null>("list_avatar_motions");
}

/** モーションフォルダ直下のファイルを 1 つ読む(name は一覧の files の値) */
export async function readAvatarMotion(name: string): Promise<ArrayBuffer> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<ArrayBuffer>("read_avatar_motion", { name });
}

/** モーションフォルダを選ぶダイアログ。キャンセルなら null */
export async function pickMotionDir(): Promise<string | null> {
  const { open } = await import("@tauri-apps/plugin-dialog");
  const picked = await open({ multiple: false, directory: true });
  return typeof picked === "string" ? picked : null;
}

/** 設定した背景の画像ファイルの中身(src-tauri/src/room.rs) */
export async function readAvatarRoomFile(): Promise<ArrayBuffer> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<ArrayBuffer>("read_avatar_room_file");
}

/** 背景のファイル(画像・HDRI・3D の部屋)を選ぶダイアログ。キャンセルなら null */
export async function pickRoomFile(): Promise<string | null> {
  const { open } = await import("@tauri-apps/plugin-dialog");
  const picked = await open({
    multiple: false,
    directory: false,
    filters: [
      {
        name: "背景(画像・HDRI・3D の部屋)",
        extensions: ["png", "jpg", "jpeg", "webp", "hdr", "glb"],
      },
    ],
  });
  return typeof picked === "string" ? picked : null;
}

/** .vrm を選ぶダイアログ。キャンセルなら null */
export async function pickVrmFile(): Promise<string | null> {
  const { open } = await import("@tauri-apps/plugin-dialog");
  const picked = await open({
    multiple: false,
    directory: false,
    filters: [{ name: "VRM", extensions: ["vrm"] }],
  });
  return typeof picked === "string" ? picked : null;
}

/** 設定の現在値と、変更する関数。失敗したらメッセージを error に入れる */
export function useShellSettings() {
  const [settings, setSettings] = useState<ShellSettings | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!isTauri()) return;
    let unlisten: (() => void) | undefined;
    let cancelled = false;
    getSettings()
      .then((s) => !cancelled && setSettings(s))
      .catch((e: unknown) => setError(String(e)));
    void onSettingsChanged((s) => setSettings(s)).then((u) => {
      if (cancelled) u();
      else unlisten = u;
    });
    return () => {
      cancelled = true;
      unlisten?.();
    };
  }, []);

  const change = useCallback(
    async (patch: Partial<ShellSettings>) => {
      if (!settings) return;
      try {
        setSettings(await updateSettings({ ...settings, ...patch }));
        setError(null);
      } catch (e) {
        setError(String(e));
      }
    },
    [settings],
  );

  return { settings, error, change };
}
