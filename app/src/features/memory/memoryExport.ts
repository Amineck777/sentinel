/**
 * 記憶の Markdown 書き出しの型と、画面に出す文。歯車「記憶と知識」と記憶の窓の両方で使う。
 * 書き出しそのものはコアが行う(core の memory/export/)。
 */

/** 前回の結果。失敗したときは error だけが入る */
export type ExportResult = {
  at: string;
  dir: string;
  error?: string;
  total?: number;
  written?: number;
  unchanged?: number;
  removed?: number;
  /** 人が直してあったので上書きしなかったファイル(名前は最大20件) */
  edited?: number;
  edited_files?: string[];
  /** 忘れた記憶だが、人が直してあったので残したファイル */
  left?: number;
  left_files?: string[];
};

export type ExportInfo = {
  dir: string;
  dir_default: string;
  nightly: boolean;
  /** 書き出し先を決めてあるか(決めるまでは夜に自動で書き出さない) */
  ready: boolean;
  warnings: string[];
  last: ExportResult | null;
};

/** 書き出しの結果を1〜2文で */
export function exportSummary(r: ExportResult): string {
  if (r.error) return `書き出せませんでした: ${r.error}`;
  const changed = [
    r.written ? `${r.written}ファイルを書き` : "",
    r.removed ? `${r.removed}ファイルを消し` : "",
  ].filter(Boolean);
  const head = `記憶 ${r.total ?? 0}件`;
  const body = changed.length ? `${changed.join("、")}ました` : "変わったものはありません";
  const notes = [
    r.edited ? `直されたファイル ${r.edited}件は上書きしていません` : "",
    r.left ? `忘れた記憶のうち、直されていた ${r.left}件は残しました` : "",
  ].filter(Boolean);
  return [`${head}。${body}`, ...notes].join("。");
}

/** 選んだ場所の注意。知らない印は出さない */
export function exportWarning(kind: string): string | null {
  switch (kind) {
    case "git":
      return "git で管理しているフォルダの中です。記憶をうっかり公開しないよう、別の場所をすすめます";
    case "cloud":
      return "クラウドと同期するフォルダのようです。記憶の中身がクラウドにも送られます";
    default:
      return null;
  }
}
