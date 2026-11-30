// api() と errorText() の確かめ(設計の健康診断 2026-11-30 の M2)。
// fetch を偽物に差し替え、コアが返すいろいろなエラーの形が、画面に出す文になるかを見る。
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, errorText, errText, type CoreInfo } from "./client";

const core: CoreInfo = { baseUrl: "http://127.0.0.1:9", token: "t" };

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("errorText", () => {
  it("detail が文なら、その文", async () => {
    const res = json(409, { detail: "汎用モード(キャラなし)には疑似感情がありません" });
    expect(await errorText(res, "/affect/reset")).toBe(
      "汎用モード(キャラなし)には疑似感情がありません",
    );
  });

  it("入力の検査に落ちたら、msg を「 / 」でつなぐ(先頭の Value error, は外す)", async () => {
    const res = json(422, {
      detail: [{ msg: "Value error, 文が空です" }, { msg: "数が大きすぎます" }, {}],
    });
    expect(await errorText(res, "/memory/edit")).toBe("文が空です / 数が大きすぎます / ");
  });

  it("本文が JSON でなければ、状態コードとパス", async () => {
    const res = new Response("Internal Server Error", { status: 500 });
    expect(await errorText(res, "/voice")).toBe("コアがエラーを返しました(500 /voice)");
  });

  it("detail が無い JSON でも、状態コードとパス", async () => {
    expect(await errorText(json(404, { error: "x" }), "/x")).toBe(
      "コアがエラーを返しました(404 /x)",
    );
  });
});

describe("api", () => {
  it("成功したら本文を返し、トークンと Content-Type を付けて呼ぶ", async () => {
    const fetchMock = vi.fn(async () => json(200, { ok: true }));
    vi.stubGlobal("fetch", fetchMock);
    const r = await api<{ ok: boolean }>(core, "/voice", {
      method: "PATCH",
      headers: { "X-Extra": "1" },
    });
    expect(r).toEqual({ ok: true });
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://127.0.0.1:9/v1/voice");
    expect(init.method).toBe("PATCH");
    expect(init.headers).toEqual({
      "Content-Type": "application/json",
      "X-Sentinel-Token": "t",
      "X-Extra": "1",
    });
  });

  it("失敗したらコアの説明をエラー文にして投げる", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => json(400, { detail: "新しい方の変更から取り消してください" })),
    );
    await expect(api(core, "/memory/undo")).rejects.toThrow("新しい方の変更から取り消してください");
  });
});

describe("errText", () => {
  it("Error ならその文、それ以外は文字列", () => {
    expect(errText(new Error("だめでした"))).toBe("だめでした");
    expect(errText("生の文字列")).toBe("生の文字列");
    expect(errText(42)).toBe("42");
  });
});
