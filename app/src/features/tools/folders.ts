/**
 * 歯車の「道具」の、触ってよいフォルダ(ADR 0123 PR4)の小さな計算。
 * 一覧はコアが持つ(GET/PUT /v1/tools/files)。画面は足し引きした一覧を丸ごと送る。
 */

export type FilesStatus = {
  /** 触ってよいフォルダ(歯車で決めていなければ既定のフォルダ1つ) */
  roots: string[];
  /** 既定のフォルダ(ドキュメント\エヴァ) */
  default: string;
  /** 歯車で一覧を決めたか */
  custom: boolean;
};

/** フォルダを足した一覧。同じフォルダは足さない(大文字小文字と末尾の区切りは無視して比べる) */
export function addRoot(roots: string[], path: string): string[] {
  const p = path.trim();
  if (!p) return roots;
  const key = (s: string) => s.replace(/[\\/]+$/, "").toLowerCase();
  return roots.some((r) => key(r) === key(p)) ? roots : [...roots, p];
}

/** フォルダを外した一覧 */
export function removeRoot(roots: string[], path: string): string[] {
  return roots.filter((r) => r !== path);
}
