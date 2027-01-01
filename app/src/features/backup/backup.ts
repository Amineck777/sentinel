/**
 * 記憶のバックアップ(ADR 0131)の型と、画面に出す文。歯車・チャット窓の知らせ・完全削除で使う。
 * 取る・戻すそのものはコアが行う(core の backup/)。
 */

/** 記憶の件数(今の記憶とバックアップを見比べるため) */
export type Counts = { messages: number; facts: number; episodes: number };

/** 前回の結果。失敗したときは error だけが入る */
export type BackupResult = {
  at: string;
  dir: string;
  error?: string;
  name?: string;
  size?: number;
  counts?: Counts;
  removed?: number;
  /** 入れられなかったもの(大きすぎるフォルダなど) */
  warnings?: string[];
};

/** 戻す予約(次の起動で入れ替わる) */
export type PendingRestore = { kind: "backup" | "undo"; at: string; name?: string; taken?: string };

export type RestoreResult = PendingRestore & { ok: boolean; error?: string | null };

/** PC の外への暗号化コピー(ADR 0132)。合言葉そのものは届かない */
export type OffsiteInfo = {
  on: boolean;
  dir: string | null;
  has_passphrase: boolean;
  warnings: string[];
  last: BackupResult | null;
  overdue: boolean;
};

export type BackupInfo = {
  /** 置き場所。決めるまでは null で、自動でも取らない */
  dir: string | null;
  dir_suggested: string | null;
  auto: boolean;
  extra_dirs: string[];
  warnings: string[];
  running: boolean;
  last: BackupResult | null;
  last_ok: { at: string; dir: string } | null;
  /** 自動で取るはずなのに、何日も取れていない */
  overdue: boolean;
  counts: Counts;
  pending: PendingRestore | null;
  can_undo: boolean;
  last_restore: RestoreResult | null;
  offsite: OffsiteInfo;
};

export type BackupItem = {
  name: string;
  /** 取った時刻(PC の時刻。時差の印なし) */
  taken: string;
  size: number;
  /** 今の記憶データの分か(false なら、前の PC など別の記憶データ) */
  mine: boolean;
  counts?: Counts;
  error?: string;
};

/** 大きさを読みやすく */
export function sizeText(bytes: number): string {
  const mb = bytes / 1024 / 1024;
  if (mb >= 1024) return `${(mb / 1024).toFixed(1)} GB`;
  if (mb < 0.1) return "0.1 MB 未満";
  return mb >= 10 ? `${Math.round(mb)} MB` : `${mb.toFixed(1)} MB`;
}

export function countsText(c: Counts): string {
  return `会話 ${c.messages}件・事実 ${c.facts}件・出来事 ${c.episodes}件`;
}

/** 前回の結果を1文で */
export function backupSummary(r: BackupResult): string {
  if (r.error) return `取れませんでした: ${r.error}`;
  const parts = [r.counts ? countsText(r.counts) : "", r.size ? sizeText(r.size) : ""];
  return `取れました(${parts.filter(Boolean).join("、")})`;
}

/** 合言葉を保存できない理由。よければ null(長さの決まりは core の backup/vault.py と同じ) */
export function passphraseProblem(first: string, second: string): string | null {
  if (first.trim().length < 12) return "合言葉は12文字以上にしてください";
  return first === second ? null : "2つの合言葉が違います";
}

/** 置き場所の注意。知らない印は出さない */
export function placeWarning(kind: string): string | null {
  switch (kind) {
    case "same_disk":
      return "記憶の本体と同じディスクの上です。そのディスクが壊れると両方なくなるので、別のディスクをすすめます";
    case "git":
      return "git で管理しているフォルダの中です。記憶をうっかり公開しないよう、別の場所をすすめます";
    case "cloud":
      return "クラウドと同期するフォルダのようです。暗号化していない記憶がクラウドにも送られます";
    default:
      return null;
  }
}

/** チャット窓に出す1行。知らせることが無ければ null */
export type Notice = {
  /** 閉じたことを覚えるための印。取れていない知らせは、閉じても次の起動でまた出す */
  key: string;
  text: string;
  error: boolean;
};

export function backupNotice(info: BackupInfo, seen: string | null): Notice | null {
  const r = info.last_restore;
  if (r && seen !== `restore:${r.at}`) {
    const what = r.kind === "undo" ? "戻す前の記憶" : "選んだ日の記憶";
    return {
      key: `restore:${r.at}`,
      text: r.ok
        ? `${what}に戻しました。`
        : `${what}に戻せませんでした。記憶は元のままです(${r.error ?? "理由は不明"})`,
      error: !r.ok,
    };
  }
  if (info.overdue) {
    const why = info.last?.error ? `(${info.last.error})` : "";
    return {
      key: "overdue",
      text: `エヴァの記憶のバックアップが何日も取れていません${why}。歯車の「バックアップ」を見てください。`,
      error: true,
    };
  }
  if (info.offsite.overdue) {
    const why = info.offsite.last?.error ? `(${info.offsite.last.error})` : "";
    return {
      key: "offsite",
      text: `PC の外へのコピーが、予定の日を過ぎても置けていません${why}。USB メモリなら挿してください。`,
      error: true,
    };
  }
  return null;
}
