import { useState } from "react";

export function Composer({
  disabled,
  onSend,
  onTypingChange,
}: {
  disabled: boolean;
  /** search: 検索ボタンが押されていたら true(このターンは必ずネット検索する) */
  onSend: (content: string, search: boolean) => void;
  /** 入力欄に文字があるか(アバターが「聞いている」姿勢になる) */
  onTypingChange?: (typing: boolean) => void;
}) {
  const [input, setInput] = useState("");
  // 検索ボタン(1回だけ効く)。送ったら戻す
  const [search, setSearch] = useState(false);
  const change = (value: string) => {
    setInput(value);
    onTypingChange?.(value.trim().length > 0);
  };

  const submit = () => {
    const content = input.trim();
    if (!content || disabled) return;
    change("");
    onSend(content, search);
    setSearch(false);
  };

  return (
    <footer className="composer">
      <textarea
        value={input}
        rows={1}
        placeholder="メッセージを入力(Enterで送信 / Shift+Enterで改行)"
        onChange={(e) => change(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            submit();
          }
        }}
      />
      <button
        type="button"
        className={`composer__search${search ? " composer__search--on" : ""}`}
        aria-pressed={search}
        title={
          search ? "次の送信でネット検索します(もう一度押すと取り消し)" : "次の送信でネット検索する"
        }
        onClick={() => setSearch((v) => !v)}
      >
        <SearchIcon /> 検索
      </button>
      <button onClick={submit} disabled={disabled || !input.trim()}>
        送信
      </button>
    </footer>
  );
}

/** 虫眼鏡のアイコン(線の SVG。アイコン集に頼らない) */
function SearchIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="10.5" cy="10.5" r="6.5" stroke="currentColor" strokeWidth="2" />
      <path d="M15.5 15.5 21 21" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
    </svg>
  );
}
