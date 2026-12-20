import { useEffect, useState } from "react";
import { MicIcon } from "../voice/MicIcon";
import { pushHistory, stepHistory } from "../keys/history";
import type { MicView } from "../voice/voiceInput";

export function Composer({
  disabled,
  onSend,
  onTypingChange,
  mic,
  onMic,
  draft,
}: {
  disabled: boolean;
  /** search: 検索ボタンが押されていたら true(このターンは必ずネット検索する) */
  onSend: (content: string, search: boolean) => void;
  /** 入力欄に文字があるか(アバターが「聞いている」姿勢になる) */
  onTypingChange?: (typing: boolean) => void;
  /** マイクの様子。null ならマイクボタンを出さない(モデルが無い・歯車でオフ。ADR 0125) */
  mic?: MicView | null;
  onMic?: () => void;
  /** 「送る前に確かめる」で聞き取った文。届いたら入力欄に入れる(n が変わるたび) */
  draft?: { text: string; n: number } | null;
}) {
  const [input, setInput] = useState("");
  // 検索ボタン(1回だけ効く)。送ったら戻す
  const [search, setSearch] = useState(false);
  const change = (value: string) => {
    setInput(value);
    onTypingChange?.(value.trim().length > 0);
  };
  // 前に送った文(↑ / ↓ で呼び戻す。ADR 0126 PR4)。index = いま見ている位置(-1 = 呼び戻していない)
  const [history, setHistory] = useState<string[]>([]);
  const [historyIndex, setHistoryIndex] = useState(-1);

  // 聞き取った文を入力欄に入れる(マスターが直して Enter で送る)。
  // 新しい draft が届いたときだけ入れる(描画中に前回の番号と比べる。React の推奨のやり方)
  const [draftN, setDraftN] = useState(0);
  if (draft && draft.n !== draftN) {
    setDraftN(draft.n);
    setInput(draft.text);
  }
  // アバターの「聞いている」姿勢は、描画のあとで知らせる(親の状態を描画中に変えない)
  useEffect(() => {
    if (draft) onTypingChange?.(draft.text.trim().length > 0);
    // onTypingChange は毎回作り直される関数なので、draft が変わったときだけ動かす
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft]);

  const submit = () => {
    const content = input.trim();
    if (!content || disabled) return;
    change("");
    setHistory((h) => pushHistory(h, content));
    setHistoryIndex(-1);
    onSend(content, search);
    setSearch(false);
  };

  return (
    <footer className="composer">
      <textarea
        value={input}
        rows={1}
        placeholder="メッセージを入力(Enterで送信 / Shift+Enterで改行)"
        onChange={(e) => {
          change(e.target.value);
          setHistoryIndex(-1); // 手で直したら、呼び戻しはそこで終わり
        }}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing) return; // 日本語の変換中は何もしない
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            submit();
            return;
          }
          // ↑ / ↓: 入力欄が空か、呼び戻した文を見ている間だけ(書きかけの文は上書きしない)
          if (
            (e.key === "ArrowUp" || e.key === "ArrowDown") &&
            !e.shiftKey &&
            !e.ctrlKey &&
            !e.altKey
          ) {
            if (input !== "" && historyIndex === -1) return;
            const step = stepHistory(history, historyIndex, e.key === "ArrowUp" ? "up" : "down");
            if (!step) return;
            e.preventDefault();
            setHistoryIndex(step.index);
            change(step.text);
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
      {mic && (
        <button
          type="button"
          className={`composer__search${mic.state !== "idle" && !mic.test ? " composer__search--on" : ""}`}
          aria-pressed={mic.state === "listening" && !mic.test}
          aria-label="声で話す"
          disabled={disabled || mic.state === "transcribing"}
          title={
            mic.state === "listening"
              ? "押すと聞き終えて送ります"
              : "押して話す(黙ると送ります)。キーは Alt+Q の長押しでも"
          }
          onClick={onMic}
        >
          <MicIcon size={16} />
        </button>
      )}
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
