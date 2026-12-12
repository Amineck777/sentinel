/**
 * 承認ゲート(ADR 0123)の画面側の型と小さな計算。
 * チャット窓のカード(ApprovalCard)とアバター窓の吹き出し(ApprovalBubble)が同じものを使う。
 *
 * 承認の中身はコアの WS イベント `approval_required` そのまま。許可するときは、受け取った
 * args_hash をそのままコアへ返す(許可したあとで中身がすり替わらないように、コアが突き合わせる)。
 */
import type { StreamEvent } from "../../api/client";

export type ApprovalView = Extract<StreamEvent, { type: "approval_required" }>;

/** マスターの答え。session は「この会話の間は聞かなくていい」 */
export type ApprovalAnswer = {
  approvalId: string;
  decision: "approve" | "decline";
  scope: "once" | "session";
};

/** POST /v1/approvals/{id} の本文 */
export function answerBody(view: ApprovalView, a: ApprovalAnswer) {
  return {
    decision: a.decision,
    args_hash: a.decision === "approve" ? view.args_hash : null,
    scope: a.scope,
    via: "button" as const,
  };
}

/** 締め切りまでの残り秒数(0 未満にはしない) */
export function secondsLeft(expiresAt: string, now: number = Date.now()): number {
  const t = Date.parse(expiresAt);
  if (Number.isNaN(t)) return 0;
  return Math.max(0, Math.ceil((t - now) / 1000));
}

/** 危険度の見出し(カードの上の小さな札) */
export function riskLabel(risk: string): string {
  switch (risk) {
    case "destructive":
      return "消す操作";
    case "external_send":
      return "外へ送る操作";
    case "write":
      return "書き換える操作";
    default:
      return "操作";
  }
}

/** 「詳しく」に出す引数の一覧(値は1行に縮めて 200 字まで) */
export function argLines(args: Record<string, unknown>): { key: string; value: string }[] {
  return Object.entries(args).map(([key, v]) => {
    const raw = typeof v === "string" ? v : JSON.stringify(v);
    const one = (raw ?? "").replace(/\s+/g, " ").trim();
    return { key, value: one.length > 200 ? `${one.slice(0, 199)}…` : one };
  });
}
