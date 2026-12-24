// 記憶の窓のタブと、一覧の並べ替えの決まりのテスト
import { describe, expect, it } from "vitest";
import type { Entity, Fact } from "./memoryApi";
import {
  defaultSorts,
  MEMORY_TABS,
  memoryTabLabel,
  orderWord,
  parseSorts,
  pickSort,
  rowDate,
  shortDate,
} from "./memoryWindow";

describe("タブの名前", () => {
  it("並びは Ctrl+1〜5 とキー一覧の説明にそろえる", () => {
    const labels = MEMORY_TABS.map((t) => memoryTabLabel(t, null));
    expect(labels).toEqual(["記憶", "知識", "確認待ち", "キャラの様子", "記録"]);
  });

  it("内面のタブはキャラの名前を付け、汎用モードなら「キャラ」", () => {
    expect(memoryTabLabel("inner", "エヴァ")).toBe("エヴァの様子");
    expect(memoryTabLabel("inner", null)).toBe("キャラの様子");
    expect(memoryTabLabel("inbox", "エヴァ")).toBe("確認待ち");
  });
});

describe("並べ替え", () => {
  it("既定は、事実と出来事が新しい順、人・ものが話に出た回数の多い順", () => {
    const s = defaultSorts();
    expect(orderWord("fact", s.fact)).toBe("新しい順");
    expect(orderWord("episode", s.episode)).toBe("新しい順");
    expect(orderWord("entity", s.entity)).toBe("多い順");
  });

  it("名前と分類は、選んだときに昇順から始める", () => {
    expect(pickSort("entity", "name").order).toBe("asc");
    expect(pickSort("fact", "category").order).toBe("asc");
    expect(pickSort("fact", "importance").order).toBe("desc");
  });

  it("保存した並べ方を読み戻す", () => {
    const saved = { ...defaultSorts(), fact: { key: "importance", order: "asc" } };
    expect(parseSorts(JSON.stringify(saved)).fact).toEqual({ key: "importance", order: "asc" });
  });

  it("壊れた値や、その種類に無い項目は既定に戻す", () => {
    expect(parseSorts(null)).toEqual(defaultSorts());
    expect(parseSorts("{こわれた")).toEqual(defaultSorts());
    // 「名前」は人・ものだけの項目
    expect(parseSorts('{"fact":{"key":"name","order":"asc"},"entity":null}')).toEqual(
      defaultSorts(),
    );
    expect(parseSorts('{"fact":{"key":"created","order":"up"}}')).toEqual(defaultSorts());
  });
});

describe("行の日付", () => {
  const fact = {
    created_at: "2026-12-01T03:00:00Z",
    updated_at: "2026-12-20T03:00:00Z",
  } as Fact;

  it("並べ替えに使っている日付を出す", () => {
    expect(rowDate(fact, { key: "created", order: "desc" })).toBe(fact.created_at);
    expect(rowDate(fact, { key: "updated", order: "desc" })).toBe(fact.updated_at);
    expect(rowDate(fact as unknown as Entity, { key: "name", order: "asc" })).toBe(fact.created_at);
  });

  it("今年なら月日だけ、違う年なら年も付ける", () => {
    const now = new Date("2026-12-22T03:00:00Z");
    expect(shortDate("2026-12-05T03:00:00Z", now)).toBe("12/5");
    expect(shortDate("2025-12-05T03:00:00Z", now)).toBe("2025/12/5");
  });
});
