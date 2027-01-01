import { describe, expect, it } from "vitest";
import {
  backupNotice,
  backupSummary,
  passphraseProblem,
  placeWarning,
  sizeText,
  type BackupInfo,
  type RestoreResult,
} from "./backup";

const INFO: BackupInfo = {
  dir: "D:\\エヴァのバックアップ",
  dir_suggested: null,
  auto: true,
  extra_dirs: [],
  warnings: [],
  running: false,
  last: null,
  last_ok: null,
  overdue: false,
  counts: { messages: 2, facts: 1, episodes: 0 },
  pending: null,
  can_undo: false,
  last_restore: null,
  offsite: {
    on: false,
    dir: null,
    has_passphrase: false,
    warnings: [],
    last: null,
    overdue: false,
  },
};

describe("バックアップの文", () => {
  it("大きさは読みやすい単位にする", () => {
    expect(sizeText(1.5 * 1024 * 1024)).toBe("1.5 MB");
    expect(sizeText(108 * 1024 * 1024)).toBe("108 MB");
    expect(sizeText(2.5 * 1024 ** 3)).toBe("2.5 GB");
  });

  it("前回の結果は、件数と大きさか、取れなかった理由を出す", () => {
    const ok = { at: "", dir: "", size: 1024 * 1024, counts: INFO.counts };
    expect(backupSummary(ok)).toBe("取れました(会話 2件・事実 1件・出来事 0件、1.0 MB)");
    expect(backupSummary({ at: "", dir: "", error: "空きが足りません" })).toContain("空きが足り");
  });

  it("合言葉は12文字以上で、2回とも同じでないと保存できない", () => {
    expect(passphraseProblem("短い", "短い")).toContain("12文字");
    expect(passphraseProblem("すいかと銀のほうきとねこ", "すいかと銀のほうきといぬ")).toContain(
      "違います",
    );
    expect(passphraseProblem("すいかと銀のほうきとねこ", "すいかと銀のほうきとねこ")).toBeNull();
  });

  it("知らない注意は出さない", () => {
    expect(placeWarning("same_disk")).toContain("同じディスク");
    expect(placeWarning("???")).toBeNull();
  });
});

describe("チャット窓の知らせ", () => {
  const restored: RestoreResult = { kind: "backup", at: "2026-12-26T03:00:00Z", ok: true };

  it("外へのコピーが遅れていれば、理由と一緒に知らせる", () => {
    const last = { at: "", dir: "E:\\", error: "外の置き場所が見つかりません: E:\\" };
    const n = backupNotice({ ...INFO, offsite: { ...INFO.offsite, overdue: true, last } }, null);
    expect(n?.key).toBe("offsite");
    expect(n?.text).toContain("見つかりません");
  });

  it("ふだんは何も出さない", () => {
    expect(backupNotice(INFO, null)).toBeNull();
  });

  it("戻した結果は、閉じるまで1回だけ出す", () => {
    const info = { ...INFO, last_restore: restored };
    const n = backupNotice(info, null);
    expect(n?.error).toBe(false);
    expect(backupNotice(info, n!.key)).toBeNull();
  });

  it("戻せなかったときは、元のままだと伝える", () => {
    const info = { ...INFO, last_restore: { ...restored, ok: false, error: "壊れている" } };
    expect(backupNotice(info, null)?.text).toContain("元のまま");
  });

  it("何日も取れていなければ理由つきで出す", () => {
    const info = { ...INFO, overdue: true, last: { at: "", dir: "", error: "ドライブが無い" } };
    expect(backupNotice(info, null)?.text).toContain("ドライブが無い");
  });
});
