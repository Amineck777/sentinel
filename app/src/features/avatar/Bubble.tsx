// 頭の上の吹き出し。話している文・考え中の「…」・困ったときの説明・居眠りの「z」を出す。
import type { AvatarApproval, ApprovalReply, AvatarProactive, ProactiveReply } from "./cueChannel";
import type { BubbleView } from "./useAvatarBehavior";
import { HIT_CLASS } from "./useClickThrough";

export function Bubble({ view, onOpenChat }: { view: BubbleView; onOpenChat?: () => void }) {
  if (!view) return null;
  if (view.kind === "sleep") {
    return (
      <div className="avatar-zz" aria-label="居眠り中">
        <span>z</span>
        <span>z</span>
      </div>
    );
  }
  if (view.kind === "thinking") {
    return (
      <div className="avatar-bubble avatar-bubble--small" role="status" aria-label="考え中">
        <span className="avatar-dots">
          <i />
          <i />
          <i />
        </span>
      </div>
    );
  }
  if (view.kind === "error") {
    return (
      <div className={`avatar-bubble avatar-bubble--error ${HIT_CLASS}`} role="alert">
        <p>申し訳ありません。今は考える力が使えないようです。</p>
        <p className="avatar-bubble__detail">{view.text}</p>
        {onOpenChat && (
          <button className="avatar-bubble__btn" onClick={onOpenChat}>
            チャットを開く
          </button>
        )}
      </div>
    );
  }
  return (
    <div className={`avatar-bubble ${HIT_CLASS}`} role="status" onClick={onOpenChat}>
      {view.speaking && (
        <div className="avatar-bubble__head">
          <SpeakerIcon />
          <span>読み上げ中</span>
        </div>
      )}
      <p className="avatar-bubble__text">{view.text}</p>
    </div>
  );
}

function SpeakerIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M11 5 6 9H2v6h4l5 4V5z" stroke="currentColor" strokeWidth="2" />
      <path d="M15.5 8.5a5 5 0 0 1 0 7" stroke="currentColor" strokeWidth="2" />
    </svg>
  );
}

/**
 * 承認のお願いの吹き出し(ADR 0123)。ふつうの吹き出しより優先して出す。
 * 「この会話の間は聞かなくていい」は書き込みの道具だけ(コアが allowSession で決める)
 */
export function ApprovalBubble({
  approval,
  onAnswer,
}: {
  approval: AvatarApproval;
  onAnswer: (reply: ApprovalReply) => void;
}) {
  const answer = (decision: ApprovalReply["decision"], scope: ApprovalReply["scope"] = "once") =>
    onAnswer({ approvalId: approval.approvalId, decision, scope });
  return (
    <div
      className={`avatar-bubble avatar-bubble--approval ${HIT_CLASS}`}
      role="alertdialog"
      aria-label="承認の確認"
    >
      <p className="avatar-bubble__text">{approval.say}</p>
      <div className="avatar-bubble__actions">
        <button className="avatar-bubble__btn" onClick={() => answer("approve")}>
          お願い
        </button>
        <button
          className="avatar-bubble__btn avatar-bubble__btn--quiet"
          onClick={() => answer("decline")}
        >
          やめて
        </button>
      </div>
      {approval.allowSession && (
        <button className="avatar-bubble__link" onClick={() => answer("approve", "session")}>
          この会話の間は聞かなくていい
        </button>
      )}
    </div>
  );
}

/**
 * エヴァからの声かけの吹き出し(ADR 0124)。「返事する」でチャットを開き、
 * 「あとで」でしばらく(歯車の「あとで」の長さ。既定2時間)話しかけないようにする
 */
export function ProactiveBubble({
  proactive,
  onAnswer,
}: {
  proactive: AvatarProactive;
  onAnswer: (answer: ProactiveReply) => void;
}) {
  const answer = (action: ProactiveReply["action"]) => onAnswer({ logId: proactive.logId, action });
  return (
    <div
      className={`avatar-bubble avatar-bubble--proactive ${HIT_CLASS}`}
      role="status"
      aria-label="エヴァからの声かけ"
    >
      <p className="avatar-bubble__text">{proactive.say}</p>
      <div className="avatar-bubble__actions">
        <button className="avatar-bubble__btn" onClick={() => answer("reply")}>
          返事する
        </button>
        <button
          className="avatar-bubble__btn avatar-bubble__btn--quiet"
          onClick={() => answer("later")}
        >
          あとで
        </button>
      </div>
    </div>
  );
}
