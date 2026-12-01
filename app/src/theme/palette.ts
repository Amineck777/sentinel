/**
 * 絵(canvas・WebGL)で描くところの色。sigma(記憶のグラフ)は CSS を通らずに自分で描くので、
 * CSS の変数をそのままは使えない。そこで、描き始めるときに theme/tokens.css の変数の値を
 * 読み出して渡す。色の正(source of truth)は tokens.css のまま、ここに値は書かない。
 *
 * 種類ごとの色分け(事実・出来事・人…、graphModel.ts の KIND_COLOR など)は「データの色」なので、
 * ここではなく graphModel.ts に置いたまま。ここは画面の地・文字・光らせる色だけ
 */

/** CSS の変数を 1 つ読む。DOM が無い(テストなど)か、未定義なら fallback */
export function cssVar(name: string, fallback = "#888888"): string {
  if (typeof document === "undefined") return fallback;
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

/** 記憶のグラフで使う画面の色。描画のたびに読むと重いので、グラフを作るときに 1 回だけ読む */
export type GraphColors = {
  /** 名札の文字 */
  label: string;
  /** 名札の箱の地 */
  labelBox: string;
  /** マウスを置いた点の輪と名札の枠 */
  hoverRing: string;
  /** 絞り込みで外れた点・線(地より少しだけ明るく、ほぼ消えて見える) */
  dimNode: string;
  dimEdge: string;
  /** 参照履歴で光らせる道すじの線 */
  trail: string;
  /** 名札の書体 */
  font: string;
};

export function readGraphColors(): GraphColors {
  return {
    label: cssVar("--text"),
    labelBox: cssVar("--surface"),
    hoverRing: cssVar("--accent"),
    dimNode: cssVar("--graph-dim-node"),
    dimEdge: cssVar("--graph-dim-edge"),
    trail: cssVar("--trail"),
    font: cssVar("--font-ui", "sans-serif"),
  };
}
