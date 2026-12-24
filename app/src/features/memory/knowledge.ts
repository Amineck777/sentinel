/**
 * 手元の資料(知識)の型と、画面に出す文。歯車「記憶と知識」と記憶の窓の「知識」タブの両方で使う。
 * 読み込みと検索はコアが行う(core の knowledge/)。元のファイルには何も書かない。
 */
import { useCallback, useEffect, useState } from "react";
import { api, errText, resolveCore } from "../../api/client";

export type KnowledgeMode = "always" | "on_request" | "off";

export type KnowledgeLast = {
  at: string;
  /** 読んだ(新しい・変わった)ファイル */
  read: number;
  /** 無くなったので外したファイル */
  removed: number;
  failed: number;
  /** 見つからなかったフォルダ(外付けドライブが外れているなど) */
  missing?: string[];
  /** 数か大きさの上限で止めた */
  limited?: boolean;
  embed_error?: string | null;
};

export type KnowledgeStatus = {
  roots: string[];
  mode: KnowledgeMode;
  running: boolean;
  last: KnowledgeLast | null;
  limits: { files: number; mb: number };
  docs: number;
  failed: number;
  chunks: number;
  embedded: number;
};

export type KnowledgeDoc = {
  id: string;
  root: string;
  path: string;
  title: string;
  mtime: number;
  read_at: string;
  error: string | null;
  chunks: number;
  used: number;
  last_used: string | null;
};

export type KnowledgeDocDetail = Omit<KnowledgeDoc, "chunks" | "used" | "last_used"> & {
  chunks: { id: string; heading: string; text: string }[];
  turns: { id: string; started_at: string; heading: string; query: string | null }[];
};

export const KNOWLEDGE_MODES: { value: KnowledgeMode; label: string; note: string }[] = [
  {
    value: "always",
    label: "いつも",
    note: "話すたびに探し、話題に近いものがあったときだけ使います",
  },
  {
    value: "on_request",
    label: "頼んだときだけ",
    note: "「メモを見て」「資料には何て書いてある?」と言ったとき",
  },
  { value: "off", label: "使わない", note: "読み込んだものは残したまま、返事には使いません" },
];

/** 今の様子を1文で。読んでいる途中なら、どこまで進んだか */
export function knowledgeSummary(s: KnowledgeStatus): string {
  if (s.running) {
    return s.chunks > s.embedded
      ? `準備しています… ${s.embedded} / ${s.chunks}(終わる前でも使えます)`
      : "フォルダを読んでいます…";
  }
  if (!s.roots.length) return "フォルダを選ぶと読み込みます";
  return `${s.docs - s.failed}ファイルを読み込み済み`;
}

/** 知っておいてほしいこと(無ければ空) */
export function knowledgeNotes(s: KnowledgeStatus): string[] {
  const notes: string[] = [];
  for (const m of s.last?.missing ?? []) {
    notes.push(`フォルダが見つかりません: ${m}(前に読んだ分は残しています)`);
  }
  if (s.last?.limited) {
    notes.push(
      `多すぎるので途中で止めました(上限は${s.limits.files.toLocaleString("ja-JP")}ファイル・` +
        `合計${s.limits.mb}MB)。使う資料だけのフォルダを選んでください`,
    );
  }
  if (s.failed) notes.push(`読めなかったファイルが${s.failed}件あります`);
  if (s.last?.embed_error) {
    notes.push(`意味での検索の準備ができず、言葉だけで探しています: ${s.last.embed_error}`);
  }
  return notes;
}

/** 読んでいる間、様子を見に行く間隔(ミリ秒) */
const POLL_MS = 1500;

/** 今の様子を読み、読み直している間は見に行き続ける。change で設定、refresh で読み直し */
export function useKnowledge() {
  const [status, setStatus] = useState<KnowledgeStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const running = status?.running ?? false;

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const got = await api<KnowledgeStatus>(await resolveCore(), "/knowledge");
        if (alive) setStatus(got);
      } catch (e) {
        if (alive) setError(`読み込めませんでした: ${errText(e)}`);
      }
    };
    void load();
    const timer = running ? setInterval(() => void load(), POLL_MS) : undefined;
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [running]);

  const send = useCallback(async (path: string, method: string, body?: object) => {
    setBusy(true);
    setError(null);
    try {
      setStatus(
        await api<KnowledgeStatus>(await resolveCore(), path, {
          method,
          body: body && JSON.stringify(body),
        }),
      );
    } catch (e) {
      setError(`変更できませんでした: ${errText(e)}`);
    } finally {
      setBusy(false);
    }
  }, []);

  return {
    status,
    error,
    busy,
    change: (body: { roots?: string[]; mode?: KnowledgeMode }) =>
      send("/knowledge/settings", "PATCH", body),
    refresh: () => send("/knowledge/refresh", "POST"),
  };
}
