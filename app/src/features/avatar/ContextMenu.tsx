// アバターを右クリックしたときのメニュー(UI 手直し設計 v0.1 の PR 5、デザイン案「メニューとランチャー」)。
// 今ある動き(チャット・記憶の窓・設定・アバターを隠す・終了)だけを並べる。
// タイマーやリマインダーなどデザイン案にある残りの項目は、機能ができてから足す(FUTURE_IDEAS.md「画面(UI)」)。
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { HIT_CLASS } from "./useClickThrough";
import { MicIcon } from "../voice/MicIcon";
import { getHotkeys, type HotkeyAction } from "../settings/hotkeys";

/** Rust の avatar_menu コマンド(main.rs)へ送る動き。名前は Rust と同じ */
export type ShellMenuAction = "chat" | "memory" | "settings" | "keys" | "hide" | "quit";
/** この窓の中で済むカメラの動き(ADR 0122 PR2)。Rust へは送らない */
export type CameraMenuAction = "camera-full" | "camera-bust" | "camera-face" | "camera-reset";
/** この窓の中で済む背景の切り替え(ADR 0122 PR3)。設定に書き、Rust が窓の大きさを替える */
export type BackgroundMenuAction = "background-transparent" | "background-room";
/** 声で話す(ADR 0125)。チャット窓へ知らせて、聞き始める / 聞き終える */
export type VoiceMenuAction = "voice";
/** メニューから選べること */
export type MenuAction =
  ShellMenuAction | CameraMenuAction | BackgroundMenuAction | VoiceMenuAction;

type Item = {
  action: ShellMenuAction | "camera-reset" | VoiceMenuAction;
  label: string;
  icon: React.ReactNode;
  /**
   * 項目の右に薄く書くキー(ADR 0126 PR4)。文字ならそのまま、
   * { hotkey } ならどこでも効くキーの「いま登録できているキー」を出す(変えられるので決め打ちしない)
   */
  hint?: string | { hotkey: HotkeyAction };
};

/** カメラの構図。1 行に並べた小さなボタンにする(縦に 3 行使うと細い窓ではメニューが長すぎる) */
const CAMERA_CHIPS: { action: CameraMenuAction; label: string }[] = [
  { action: "camera-full", label: "全身" },
  { action: "camera-bust", label: "胸から上" },
  { action: "camera-face", label: "顔" },
];

/** 背景のモード。カメラの構図の下に、同じ小さなボタンで並べる */
const BACKGROUND_CHIPS: { action: BackgroundMenuAction; label: string }[] = [
  { action: "background-transparent", label: "透明" },
  { action: "background-room", label: "部屋" },
];

/** 並び順。null は区切り線(よく使うものを上、窓を消す・終了は下に分ける) */
const ITEMS: (Item | null)[] = [
  { action: "chat", label: "チャットを開く", icon: <ChatIcon />, hint: { hotkey: "chat" } },
  {
    action: "voice",
    label: "声で話す",
    icon: <MicIcon className="avatar-menu__icon" size={16} />,
    hint: { hotkey: "voice" },
  },
  { action: "memory", label: "記憶の窓を開く", icon: <MemoryIcon /> },
  { action: "settings", label: "設定", icon: <SettingsIcon />, hint: "Ctrl+," },
  { action: "keys", label: "キー一覧", icon: <KeysIcon />, hint: "Ctrl+/" },
  null,
  // ここにカメラの構図の行(CAMERA_CHIPS)が入る。下の描画で "camera-reset" の前に差し込む
  { action: "camera-reset", label: "カメラを正面に戻す", icon: <CameraIcon />, hint: "0" },
  null,
  { action: "hide", label: "アバターを隠す", icon: <HideIcon />, hint: { hotkey: "avatar" } },
  { action: "quit", label: "終了", icon: <PowerIcon /> },
];

export function ContextMenu(props: {
  /** 右クリックした位置(窓の中の CSS ピクセル) */
  x: number;
  y: number;
  onSelect: (action: MenuAction) => void;
  /** いまの背景のモード(押されている側のボタンに印を付ける) */
  backgroundMode: "transparent" | "room";
  onClose: () => void;
}) {
  const { x, y, onSelect, onClose, backgroundMode } = props;
  const ref = useRef<HTMLDivElement>(null);
  // どこでも効くキーの、いま登録できているキー(項目の右に書く)。聞けなければ書かない
  const [hotkeys, setHotkeys] = useState<Partial<Record<HotkeyAction, string>>>({});
  useEffect(() => {
    let alive = true;
    getHotkeys().then(
      (list) => {
        if (!alive) return;
        const map: Partial<Record<HotkeyAction, string>> = {};
        for (const h of list) if (h.active) map[h.action] = h.active;
        setHotkeys(map);
      },
      () => {},
    );
    return () => {
      alive = false;
    };
  }, []);
  const hintText = (h: Item["hint"]) => (typeof h === "object" ? hotkeys[h.hotkey] : h);
  // 窓は細いので、メニューがはみ出すときは窓の中へ押し戻す(描いて大きさが分かってから決める)
  const [pos, setPos] = useState({ left: x, top: y });
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const left = Math.max(4, Math.min(x, window.innerWidth - r.width - 4));
    const top = Math.max(4, Math.min(y, window.innerHeight - r.height - 4));
    setPos({ left, top });
    // 開いたら最初の項目にフォーカス(キーボードでも選べるように)
    el.querySelector("button")?.focus();
  }, [x, y]);

  // 閉じる条件: メニューの外を押した・Esc・窓からフォーカスが外れた(下のアプリを押したとき)
  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    window.addEventListener("blur", onClose);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("blur", onClose);
    };
  }, [onClose]);

  // マウスを乗せた項目へフォーカスも移す。開いたときに最初の項目へ置いたフォーカスが残ると、
  // 「チャットを開く」とマウスの下の項目の2つが塗られて見えるため(2026-12-21 悠斗の指摘)。
  // 矢印キーもマウスで選んだ所から続けて動ける
  const onPointerMove = (e: React.PointerEvent) => {
    const btn = (e.target as HTMLElement).closest("button");
    if (btn && btn !== document.activeElement) btn.focus({ preventScroll: true });
  };

  // 上下の矢印で項目を移る(メニューらしい操作)
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const buttons = Array.from(ref.current?.querySelectorAll("button") ?? []);
    const i = buttons.indexOf(document.activeElement as HTMLButtonElement);
    const next = e.key === "ArrowDown" ? i + 1 : i - 1;
    buttons[(next + buttons.length) % buttons.length]?.focus();
  };

  return (
    <div
      ref={ref}
      className={`avatar-menu ${HIT_CLASS}`}
      role="menu"
      aria-label="アバターのメニュー"
      style={{ left: pos.left, top: pos.top }}
      onKeyDown={onKeyDown}
      onPointerMove={onPointerMove}
      onContextMenu={(e) => e.preventDefault()}
    >
      {ITEMS.map((item, i) =>
        item ? (
          item.action === "camera-reset" ? (
            <div key="camera" role="group" aria-label="カメラ">
              <div className="avatar-menu__chips">
                {CAMERA_CHIPS.map((c) => (
                  <button
                    key={c.action}
                    type="button"
                    role="menuitem"
                    className="avatar-menu__chip"
                    onClick={() => {
                      onClose();
                      onSelect(c.action);
                    }}
                  >
                    {c.label}
                  </button>
                ))}
              </div>
              <div className="avatar-menu__chips">
                <span className="avatar-menu__chips-label">背景</span>
                {BACKGROUND_CHIPS.map((c) => (
                  <button
                    key={c.action}
                    type="button"
                    role="menuitemradio"
                    aria-checked={c.action === `background-${backgroundMode}`}
                    className={`avatar-menu__chip${
                      c.action === `background-${backgroundMode}` ? " on" : ""
                    }`}
                    onClick={() => {
                      onClose();
                      onSelect(c.action);
                    }}
                  >
                    {c.label}
                  </button>
                ))}
              </div>
              <button
                type="button"
                role="menuitem"
                className="avatar-menu__item"
                onClick={() => {
                  onClose();
                  onSelect(item.action);
                }}
              >
                {item.icon}
                <span>{item.label}</span>
                <Hint text={hintText(item.hint)} />
              </button>
            </div>
          ) : (
            <button
              key={item.action}
              type="button"
              role="menuitem"
              className="avatar-menu__item"
              onClick={() => {
                onClose();
                onSelect(item.action);
              }}
            >
              {item.icon}
              <span>{item.label}</span>
              <Hint text={hintText(item.hint)} />
            </button>
          )
        ) : (
          <div key={`sep-${i}`} className="avatar-menu__sep" role="separator" />
        ),
      )}
    </div>
  );
}

/** 項目の右に薄く書くキー。無ければ何も出さない */
function Hint(props: { text: string | undefined }) {
  return props.text ? <kbd className="avatar-menu__key">{props.text}</kbd> : null;
}

// --- アイコン(デザイン案と同じ線の SVG。アイコン集には頼らない) ---

function Svg({ children }: { children: React.ReactNode }) {
  return (
    <svg
      className="avatar-menu__icon"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}
function ChatIcon() {
  return (
    <Svg>
      <path d="M4 5h16v11H9l-5 4z" />
    </Svg>
  );
}
function MemoryIcon() {
  return (
    <Svg>
      <circle cx="6" cy="7" r="2" />
      <circle cx="18" cy="6" r="2" />
      <circle cx="12" cy="12" r="2.2" />
      <circle cx="7" cy="18" r="2" />
      <path d="M7.6 8.1 10.3 10.8M16.3 7.1 13.7 10.6M10.9 13.8 8.2 16.5" />
    </Svg>
  );
}
function SettingsIcon() {
  return (
    <Svg>
      <path d="M4 7h10M18 7h2M4 17h2M10 17h10" />
      <circle cx="16" cy="7" r="2" />
      <circle cx="8" cy="17" r="2" />
    </Svg>
  );
}
function HideIcon() {
  return (
    <Svg>
      <path d="M3 12s3.5-6 9-6 9 6 9 6-3.5 6-9 6-9-6-9-6z" />
      <path d="M4 4l16 16" />
    </Svg>
  );
}
function PowerIcon() {
  return (
    <Svg>
      <path d="M12 4v8" />
      <path d="M7 7a7 7 0 1 0 10 0" />
    </Svg>
  );
}

/** キーボードのアイコン(キー一覧) */
function KeysIcon() {
  return (
    <Svg>
      <rect x="3" y="6" width="18" height="12" rx="2" />
      <path d="M7 10h.01M11 10h.01M15 10h.01M7 14h10" />
    </Svg>
  );
}

function CameraIcon() {
  return (
    <Svg>
      <path d="M4 8h3l2-3h6l2 3h3v11H4z" />
      <circle cx="12" cy="13" r="3.5" />
    </Svg>
  );
}
