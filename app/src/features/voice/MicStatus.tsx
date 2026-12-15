/**
 * 入力欄の上に出す「声で話す」の一行(ADR 0125 PR4)。
 * 聞いている間は音量バーと「どうすると送られるか」、文字にしている間はその旨、失敗したらその理由。
 * マイクテスト(歯車)の回は歯車の中に出すので、ここには出さない。
 */
import type { MicView } from "./voiceInput";
import { MicIcon } from "./MicIcon";

export function MicStatus({ mic, error }: { mic: MicView; error: string | null }) {
  if (mic.state === "idle" || mic.test) {
    if (!error) return null;
    return (
      <p className="mic-status mic-status--error" role="alert">
        声で話せません: {error}
      </p>
    );
  }
  return (
    <p className="mic-status" role="status">
      <MicIcon />
      {mic.state === "listening" ? (
        <>
          <span className="mic-status__bar" aria-hidden="true">
            <span style={{ width: `${Math.round(mic.level * 100)}%` }} />
          </span>
          {mic.mode === "hold"
            ? "聞いています… キーを離すと送ります"
            : "聞いています… 黙ると送ります(もう一度押しても送ります)"}
        </>
      ) : (
        "文字にしています…"
      )}
    </p>
  );
}
