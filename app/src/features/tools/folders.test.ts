import { describe, expect, it } from "vitest";
import { addRoot, removeRoot } from "./folders";

describe("触ってよいフォルダの足し引き", () => {
  it("同じフォルダは二重に足さない", () => {
    const roots = ["C:\\Users\\a\\Documents\\エヴァ"];
    expect(addRoot(roots, "c:\\users\\a\\documents\\エヴァ\\")).toEqual(roots);
    expect(addRoot(roots, "  ")).toEqual(roots);
    expect(addRoot(roots, "D:\\仕事")).toEqual([...roots, "D:\\仕事"]);
  });
  it("外す", () => {
    expect(removeRoot(["A", "B"], "A")).toEqual(["B"]);
  });
});
