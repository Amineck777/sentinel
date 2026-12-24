import { describe, expect, it } from "vitest";
import { knowledgeNotes, knowledgeSummary, type KnowledgeStatus } from "./knowledge";

const base: KnowledgeStatus = {
  roots: ["C:\\メモ"],
  mode: "always",
  running: false,
  last: { at: "2026-12-24T10:00:00Z", read: 3, removed: 0, failed: 0 },
  limits: { files: 2000, mb: 20 },
  docs: 3,
  failed: 0,
  chunks: 12,
  embedded: 12,
};

describe("手元の資料の様子の文", () => {
  it("読み込み済みの数。読めなかったファイルは数えない", () => {
    expect(knowledgeSummary(base)).toBe("3ファイルを読み込み済み");
    expect(knowledgeSummary({ ...base, failed: 1 })).toBe("2ファイルを読み込み済み");
    expect(knowledgeSummary({ ...base, roots: [], docs: 0 })).toBe("フォルダを選ぶと読み込みます");
  });

  it("途中なら、どこまで進んだか", () => {
    expect(knowledgeSummary({ ...base, running: true, embedded: 4 })).toContain("4 / 12");
    expect(knowledgeSummary({ ...base, running: true })).toBe("フォルダを読んでいます…");
  });

  it("知らせることが無ければ空、あれば理由ごとに1つ", () => {
    expect(knowledgeNotes(base)).toEqual([]);
    const notes = knowledgeNotes({
      ...base,
      failed: 2,
      last: { ...base.last!, missing: ["E:\\"], limited: true, embed_error: "x" },
    });
    expect(notes).toHaveLength(4);
    expect(notes[1]).toContain("2,000ファイル");
  });
});
