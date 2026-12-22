import { describe, expect, it } from "vitest";
import { exportSummary, exportWarning } from "./memoryExport";

const base = { at: "2026-12-22T00:00:00Z", dir: "C:\\記憶", total: 12 };

describe("書き出しの結果の文", () => {
  it("書いた数と消した数を言う", () => {
    expect(exportSummary({ ...base, written: 3, removed: 1 })).toBe(
      "記憶 12件。3ファイルを書き、1ファイルを消しました",
    );
    expect(exportSummary({ ...base, written: 2, removed: 0 })).toBe(
      "記憶 12件。2ファイルを書きました",
    );
  });
  it("変わっていなければそう言う", () => {
    expect(exportSummary({ ...base, written: 0, removed: 0 })).toContain(
      "変わったものはありません",
    );
  });
  it("直されたファイルを上書きしていないことを必ず知らせる", () => {
    const text = exportSummary({ ...base, written: 0, edited: 2, left: 1 });
    expect(text).toContain("直されたファイル 2件は上書きしていません");
    expect(text).toContain("直されていた 1件は残しました");
  });
  it("失敗は理由を出す", () => {
    expect(exportSummary({ ...base, error: "書けません" })).toBe(
      "書き出せませんでした: 書けません",
    );
  });
});

it("場所の注意は、知っているものだけ出す", () => {
  expect(exportWarning("git")).toContain("公開");
  expect(exportWarning("cloud")).toContain("クラウド");
  expect(exportWarning("?")).toBeNull();
});
