// 承認のカード(チャット窓。ADR 0123)。入力欄の上に出し、ボタンで答える。
// エヴァのセリフ(say)を見出しに、何をするか(summary)と残り時間、「詳しく」で道具と引数を見せる。
import { useEffect, useState } from "react";
import {
  argLines,
  riskLabel,
  secondsLeft,
  type ApprovalAnswer,
  type ApprovalView,
} from "./approval";

export function ApprovalCard({
  view,
  onAnswer,
}: {
  view: ApprovalView;
  onAnswer: (a: ApprovalAnswer) => void;
}) {
  const [left, setLeft] = useState(() => secondsLeft(view.expires_at));
  const [open, setOpen] = useState(false);
  // 残り時間を1秒ごとに数え直す(0 になったらコアが時間切れにして、カードは消える)。
  // 承認が替わったときは、呼ぶ側が key で作り直すので、ここで初期値を入れ直さなくてよい
  useEffect(() => {
    const id = window.setInterval(() => setLeft(secondsLeft(view.expires_at)), 1000);
    return () => window.clearInterval(id);
  }, [view.expires_at]);

  const answer = (decision: ApprovalAnswer["decision"], scope: ApprovalAnswer["scope"] = "once") =>
    onAnswer({ approvalId: view.approval_id, decision, scope });

  return (
    <section
      className={`approval approval--${view.risk}`}
      role="alertdialog"
      aria-label="承認の確認"
    >
      <header className="approval__head">
        <span className="approval__risk">{riskLabel(view.risk)}</span>
        <span className="approval__left">あと {left} 秒</span>
      </header>
      <p className="approval__say">{view.say}</p>
      {/* セリフに要約が入っているときは同じ文を二度出さない */}
      {!view.say.includes(view.summary) && <p className="approval__summary">{view.summary}</p>}
      <button type="button" className="approval__more" onClick={() => setOpen((v) => !v)}>
        {open ? "詳しくを閉じる" : "詳しく"}
      </button>
      {open && (
        <dl className="approval__detail">
          <dt>道具</dt>
          <dd>
            <code>{view.tool_id}</code>
          </dd>
          {argLines(view.args).map((a) => (
            <div key={a.key} className="approval__arg">
              <dt>{a.key}</dt>
              <dd>
                <code>{a.value}</code>
              </dd>
            </div>
          ))}
        </dl>
      )}
      <div className="approval__actions">
        <button type="button" className="approval__yes" onClick={() => answer("approve")}>
          お願い
        </button>
        <button type="button" className="approval__no" onClick={() => answer("decline")}>
          やめて
        </button>
        {view.allow_session && (
          <button
            type="button"
            className="approval__session"
            onClick={() => answer("approve", "session")}
          >
            この会話の間は聞かなくていい
          </button>
        )}
      </div>
      <p className="approval__hint">
        {view.allow_text
          ? "入力欄に「はい」「やめて」と打っても答えられます。"
          : "この操作はボタンでだけ許可できます(「やめて」は入力欄でも大丈夫です)。"}
      </p>
    </section>
  );
}
