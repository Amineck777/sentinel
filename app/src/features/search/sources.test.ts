import { describe, expect, it } from "vitest";
import { isWebUrl, shortDate, stripCitations } from "./sources";

describe("出典の部品", () => {
  it("出典の番号を抜く(感情タグや普通の括弧は残す)", () => {
    expect(stripCitations("晴れです[1]。雨は[1][2]夜から[2, 3]。")).toBe("晴れです。雨は夜から。");
    expect(stripCitations("全角も［1］消す")).toBe("全角も消す");
    expect(stripCitations("[joy]はい")).toBe("[joy]はい");
  });

  it("http / https だけを開ける URL とみなす", () => {
    expect(isWebUrl("https://example.com/a")).toBe(true);
    expect(isWebUrl("HTTP://example.com")).toBe(true);
    expect(isWebUrl("file:///C:/x")).toBe(false);
    expect(isWebUrl("javascript:alert(1)")).toBe(false);
    expect(isWebUrl("https://e.com/ a")).toBe(false);
  });

  it("日付を短くする", () => {
    expect(shortDate("2026-11-28T10:00:00Z")).toBe("11/28");
    expect(shortDate(null)).toBe("");
    expect(shortDate("昨日")).toBe("");
  });
});
