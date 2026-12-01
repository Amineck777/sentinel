/**
 * アバター窓の「手のカーソル」(アバターに触れる機能。2026-12-01 悠斗の提案)。
 *
 * ふつうの矢印カーソルのままだと、触れている感じが出ない。そこで体の上では大きめの手に替える:
 *   - 頭・髪の上: 開いた手のひら(撫でられる場所だと分かるように)
 *   - ほかの部位の上: 人さし指(つつく)
 *   - 撫でている最中: 手のひらを左右に傾ける(往復ごとに向きを替えて、撫でている動きに見せる)
 *   - 窓を動かしている最中: つかむ手(CSS の grabbing)
 *   - 体の外: いつもの矢印
 *
 * 絵は SVG をそのまま data URL にしてカーソルに使う(画像ファイルを増やさない)。
 * 大きさは 48px。Chromium(WebView2)は 32px を超えるカーソルを、窓の端など一部の場所では
 * 出さずに次の候補(ここでは pointer / grab)へ落とすので、その場合もふつうに操作できる。
 * DOM も three.js も使わない純粋な関数だけにしてある(テストで中身を確かめられる)。
 */
import { STROKEABLE, type TouchPart } from "./touchParts";

/** カーソルの種類 */
export type HandCursor = "default" | "point" | "palm" | "pet-left" | "pet-right" | "grabbing";

/** カーソルの絵の一辺(px) */
export const CURSOR_SIZE = 48;

// 手の色(肌色に近い白)と縁取り(濃い茶)。どんな壁紙の上でも見えるように縁を太めにする
const FILL = "#fff6ec";
const LINE = "#4a3628";

/** 開いた手のひら(指が上)。rotate は傾き(度) */
function palmSvg(rotate: number): string {
  return (
    `<g transform="rotate(${rotate} 24 26)" fill="${FILL}" stroke="${LINE}" stroke-width="2" stroke-linejoin="round">` +
    // 指4本(左から 人さし指・中指・薬指・小指)
    `<rect x="13" y="8" width="6" height="18" rx="3"/>` +
    `<rect x="19.5" y="5" width="6" height="20" rx="3"/>` +
    `<rect x="26" y="6" width="6" height="20" rx="3"/>` +
    `<rect x="32.5" y="10" width="5.5" height="16" rx="2.75"/>` +
    // 親指(斜め左下へ開く)
    `<rect x="4" y="20" width="6" height="14" rx="3" transform="rotate(-35 7 27)"/>` +
    // 手のひら(指の付け根を隠すよう、最後に重ねる)
    `<rect x="12" y="18" width="26" height="22" rx="9"/>` +
    `</g>`
  );
}

/** 人さし指を立てた手(つつく)。指先が左上の (16, 3) */
function pointSvg(): string {
  return (
    `<g fill="${FILL}" stroke="${LINE}" stroke-width="2" stroke-linejoin="round">` +
    `<rect x="13" y="2" width="7" height="24" rx="3.5"/>` +
    `<rect x="6" y="24" width="7" height="12" rx="3.5" transform="rotate(-30 9 30)"/>` +
    `<rect x="11" y="22" width="26" height="20" rx="8"/>` +
    // 握った指の関節(手のひらの上の端に並べる)
    `<rect x="19" y="19" width="6.5" height="8" rx="3.25"/>` +
    `<rect x="25" y="20" width="6.5" height="8" rx="3.25"/>` +
    `<rect x="31" y="22" width="6" height="7" rx="3"/>` +
    `</g>`
  );
}

/** SVG の中身 → CSS の url()。ホットスポット(クリックが効く点)と、出せないときの代わりを付ける */
function toCss(body: string, hotX: number, hotY: number, fallback: string): string {
  const svg =
    `<svg xmlns="http://www.w3.org/2000/svg" width="${CURSOR_SIZE}" height="${CURSOR_SIZE}" ` +
    `viewBox="0 0 48 48">${body}</svg>`;
  return `url("data:image/svg+xml,${encodeURIComponent(svg)}") ${hotX} ${hotY}, ${fallback}`;
}

// 毎回作らないよう、種類ごとに1回だけ作っておく
const CSS: Record<HandCursor, string> = {
  default: "",
  // 指先がクリックの点
  point: toCss(pointSvg(), 16, 3, "pointer"),
  // 手のひらの真ん中がクリックの点(撫でる手の感覚に合わせる)
  palm: toCss(palmSvg(0), 24, 26, "grab"),
  "pet-left": toCss(palmSvg(-14), 24, 26, "grab"),
  "pet-right": toCss(palmSvg(14), 24, 26, "grab"),
  grabbing: "grabbing",
};

/** 種類 → CSS の cursor の値。"" はスタイルシートの値(いつもの矢印・grab)に戻す */
export function cursorCss(kind: HandCursor): string {
  return CSS[kind];
}

/** マウスを乗せている部位 → カーソル。null は体の外 */
export function hoverCursor(part: TouchPart | null): HandCursor {
  if (part === null) return "default";
  return STROKEABLE.has(part) ? "palm" : "point";
}

/** 撫での往復の回数 → 傾けた手のひら(往復ごとに左右を入れ替える) */
export function pettingCursor(strokes: number): HandCursor {
  return strokes % 2 === 0 ? "pet-left" : "pet-right";
}
