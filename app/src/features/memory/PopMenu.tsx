import { useEffect, useRef, useState, type ReactNode } from "react";

/**
 * 押すと開く小さな板。グラフの「表示」と、詳細の「…」で使う。
 * ふだん使わない操作をしまっておく場所。外を押すか Esc で閉じる。
 */
export function PopMenu(props: {
  label: ReactNode;
  title: string; // 読み上げと、マウスを置いたときの説明
  className?: string;
  /** 中のボタンを押したら閉じるか(「…」は閉じる。「表示」は続けて選ぶので閉じない) */
  closeOnPick?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const outside = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    const escape = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.isComposing) return;
      e.preventDefault();
      setOpen(false);
      button.current?.focus(); // 板と一緒に消える場所にフォーカスを残さない
    };
    // グラフ(Sigma)が押した知らせを途中で止めることがあるので、先に受け取る(capture)
    document.addEventListener("pointerdown", outside, true);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside, true);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  return (
    <div className="mem-pop" ref={root}>
      <button
        ref={button}
        className={props.className}
        title={props.title}
        aria-label={props.title}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        {props.label}
      </button>
      {open && (
        <div
          className="mem-pop__panel"
          role="group"
          aria-label={props.title}
          onClick={(e) => {
            if (props.closeOnPick && (e.target as HTMLElement).closest("button")) setOpen(false);
          }}
        >
          {props.children}
        </div>
      )}
    </div>
  );
}
