// アバターを右クリックしたときのメニュー(UI 手直し設計 v0.1 の PR 5、デザイン案「メニューとランチャー」)。
// 今ある動き(チャット・記憶の窓・設定・アバターを隠す・終了)だけを並べる。
// タイマーやリマインダーなどデザイン案にある残りの項目は、機能ができてから足す(FUTURE_IDEAS.md「画面(UI)」)。
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { HIT_CLASS } from "./useClickThrough";

/** メニューから選べること。Rust の avatar_menu コマンド(main.rs)の名前と同じ */
export type MenuAction = "chat" | "memory" | "settings" | "hide" | "quit";

type Item = { action: MenuAction; label: string; icon: React.ReactNode };

/** 並び順。null は区切り線(よく使うものを上、窓を消す・終了は下に分ける) */
const ITEMS: (Item | null)[] = [
  { action: "chat", label: "チャットを開く", icon: <ChatIcon /> },
  { action: "memory", label: "記憶の窓を開く", icon: <MemoryIcon /> },
  { action: "settings", label: "設定", icon: <SettingsIcon /> },
  null,
  { action: "hide", label: "アバターを隠す", icon: <HideIcon /> },
  { action: "quit", label: "終了", icon: <PowerIcon /> },
];

export function ContextMenu(props: {
  /** 右クリックした位置(窓の中の CSS ピクセル) */
  x: number;
  y: number;
  onSelect: (action: MenuAction) => void;
  onClose: () => void;
}) {
  const { x, y, onSelect, onClose } = props;
  const ref = useRef<HTMLDivElement>(null);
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
      onContextMenu={(e) => e.preventDefault()}
    >
      {ITEMS.map((item, i) =>
        item ? (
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
          </button>
        ) : (
          <div key={`sep-${i}`} className="avatar-menu__sep" role="separator" />
        ),
      )}
    </div>
  );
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
