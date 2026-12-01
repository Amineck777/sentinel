/**
 * ネット検索の出典まわりの小さな部品(ADR 0119 の PR3)。
 *
 * - SourceSet: コアの sources イベントの中身(検索語と出典の一覧)。本文の抜粋は来ない
 * - stripCitations: 吹き出しなど短く見せる所から [1] のような出典の番号を抜く
 * - openExternal: 出典のリンクを既定のブラウザで開く(Tauri では Rust 側が URL を確かめてから開く)
 */

export type Source = {
  n: number;
  title: string;
  url: string;
  domain: string;
  published: string | null;
};

export type SourceSet = {
  /** 検索語。マスターが渡した URL を読んだときは null */
  query: string | null;
  tool_id: string;
  sources: Source[];
};

/** [1]・[1][2]・[1, 2]・全角の[1]を取り除く(コアの strip_citations と同じ決まり) */
export function stripCitations(text: string): string {
  return text.replace(/\s?[[［]\s*\d+(\s*[,、]\s*\d+)*\s*[\]］]/g, "");
}

/** 開いてよい URL か(http / https だけ)。Rust 側でも同じ確認をする */
export function isWebUrl(url: string): boolean {
  // 空白と制御文字(文字コード 32 未満)を含むものは開かない
  return (
    /^https?:\/\//i.test(url) && ![...url].some((ch) => /\s/.test(ch) || ch.charCodeAt(0) < 32)
  );
}

/** 出典を既定のブラウザで開く。ブラウザ開発では新しいタブ */
export async function openExternal(url: string): Promise<void> {
  if (!isWebUrl(url)) return;
  if ("__TAURI_INTERNALS__" in window) {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("open_external", { url });
  } else {
    window.open(url, "_blank", "noopener,noreferrer");
  }
}

/** 日付(ISO の先頭)を「11/28」のように短くする。読めなければ空 */
export function shortDate(published: string | null): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(published ?? "");
  return m ? `${Number(m[2])}/${Number(m[3])}` : "";
}
