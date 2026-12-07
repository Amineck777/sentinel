// モーションフォルダのファイルを、どの仕草に使うか決める(ADR 0121 の PR5)。
// three.js は使わない(テストしやすく、歯車の画面からも同じ決め方で一覧を出すため)。
//
// 決め方:
//   1. motions.yaml に「仕草名: ファイル名」と書いてあれば、それを使う
//   2. 書いていない仕草は、ファイル名(拡張子を除く)が仕草名と同じものを使う(bow.vrma、wave.fbx)
//   3. 同じ名前の .vrma と .fbx が両方あれば .vrma を使う(VRM 用に作られていて、変換が要らない)
// 名前が合わないファイルは使わずに「使っていないファイル」として一覧に出す。

import { GESTURE_NAMES } from "./gestures";
import type { IdleActionName } from "./idleLife";

/** 待機中のときどきの仕草の名前(idleLife.ts の IDLE_ACTIONS と同じ) */
const IDLE_ACTION_NAMES: readonly IdleActionName[] = ["hair", "apron", "refold", "yawn", "stretch"];

/**
 * ファイルで置き換えられる名前。
 * idle は待機ポーズそのもの(繰り返し再生する)。ほかは 1 回だけ再生する仕草
 */
export const CLIP_NAMES = ["idle", ...GESTURE_NAMES, ...IDLE_ACTION_NAMES] as const;
export type ClipName = (typeof CLIP_NAMES)[number];

/** 歯車の一覧に出す名前(会話の仕草は gestures.ts の GESTURE_LABEL と同じ) */
export const CLIP_LABEL: Record<ClipName, string> = {
  idle: "待機ポーズ",
  bow: "お辞儀",
  nod: "うなずき",
  tilt: "首をかしげる",
  hand_chest: "胸に手",
  hand_mouth: "口元に手",
  think: "考える",
  present: "手で示す",
  wave: "手を振る",
  hair: "髪を耳にかける",
  apron: "エプロンを整える",
  refold: "手を組み直す",
  yawn: "あくび",
  stretch: "伸び",
};

export const isClipName = (v: string): v is ClipName =>
  (CLIP_NAMES as readonly string[]).includes(v);

export type MotionPlan = {
  /** 仕草名 → 使うファイル名 */
  use: Partial<Record<ClipName, string>>;
  /** どの仕草にも使っていないファイル */
  unused: string[];
  /** motions.yaml の書き間違い(知らない仕草名・無いファイル)。歯車の画面に出す */
  problems: string[];
};

const stem = (file: string) => file.replace(/\.[^.]+$/, "");
const isVrma = (file: string) => /\.vrma$/i.test(file);

/**
 * motions.yaml を読む。書けるのは「仕草名: ファイル名」の行だけ(# から後ろはメモ)。
 * YAML の読み込み部品を足さずに済むよう、この 1 行の形だけを受ける
 */
export function parseMapping(text: string): { pairs: [string, string][]; problems: string[] } {
  const pairs: [string, string][] = [];
  const problems: string[] = [];
  text.split(/\r?\n/).forEach((raw, i) => {
    const line = raw.replace(/(^|\s)#.*$/, "").trim();
    if (!line) return;
    const m = /^([A-Za-z_]+)\s*:\s*(.+)$/.exec(line);
    if (!m) {
      problems.push(`motions.yaml ${i + 1} 行目: 「仕草名: ファイル名」の形で書いてください`);
      return;
    }
    // 'bow.vrma' や "bow.vrma" のように引用符で囲んでもよい
    pairs.push([m[1], m[2].trim().replace(/^(["'])(.*)\1$/, "$2")]);
  });
  return { pairs, problems };
}

/** フォルダのファイル一覧と motions.yaml の中身から、仕草ごとに使うファイルを決める */
export function resolveMotions(files: string[], mapping: string | null): MotionPlan {
  const use: Partial<Record<ClipName, string>> = {};
  const parsed = mapping ? parseMapping(mapping) : { pairs: [], problems: [] };
  const problems = [...parsed.problems];
  // Windows ではファイル名の大文字・小文字を区別しないので、比べるときもそろえる
  const byLower = new Map(files.map((f) => [f.toLowerCase(), f]));

  // 1. motions.yaml に書いたもの
  for (const [name, file] of parsed.pairs) {
    if (!isClipName(name)) {
      problems.push(
        `motions.yaml: 知らない仕草名です: ${name}(使えるのは ${CLIP_NAMES.join(", ")})`,
      );
      continue;
    }
    const found = byLower.get(file.toLowerCase());
    if (!found) {
      problems.push(`motions.yaml: ${name} のファイルが見つかりません: ${file}`);
      continue;
    }
    use[name] = found;
  }
  // 2・3. ファイル名が仕草名と同じもの(.vrma を先に見る)
  const ordered = [...files].sort((a, b) => Number(isVrma(b)) - Number(isVrma(a)));
  for (const file of ordered) {
    const name = stem(file).toLowerCase();
    if (isClipName(name) && use[name] === undefined) use[name] = file;
  }

  const used = new Set(Object.values(use));
  return { use, unused: files.filter((f) => !used.has(f)), problems };
}
