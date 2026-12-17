import { useEffect, useRef } from "react";
import { SourceList } from "../search/SourceList";
import { Msg, Searching } from "./types";
import { MicIcon } from "../voice/MicIcon";

export function MessageLog({ msgs, searching }: { msgs: Msg[]; searching?: Searching | null }) {
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [msgs, searching]);

  return (
    <main className="log">
      {msgs.length === 0 && (
        <p className="empty">
          メッセージを送るとここに会話が表示されます。LLMがOFFLINEのときはオフライン応答が返ります。
        </p>
      )}
      {msgs.map((m, i) =>
        m.role === "system" ? (
          <p key={i} className="sysnote">
            {m.text}
          </p>
        ) : (
          <div key={i} className={`msg msg--${m.role}`}>
            <div className="bubble">
              {m.voice && (
                <span className="bubble__voice" title="声で話した">
                  <MicIcon size={12} />
                </span>
              )}
              {m.text}
              {m.sources && m.sources.sources.length > 0 && <SourceList set={m.sources} />}
            </div>
          </div>
        ),
      )}
      {searching && (
        // 検索している間だけ出す一行(何を外へ問い合わせているかが見える)
        <p className="sysnote sysnote--search" role="status">
          {searching.query
            ? `「${searching.query}」をネットで調べています…`
            : searching.url
              ? "ページを読んでいます…"
              : "ネットで調べています…"}
        </p>
      )}
      <div ref={bottomRef} />
    </main>
  );
}
