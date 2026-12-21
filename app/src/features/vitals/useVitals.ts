import { useEffect, useState } from "react";
import { api, type CoreInfo } from "../../api/client";
import type { Vitals } from "./vitalsMath";

/** コアが間隔を返す前(最初の1回)と、失敗したときに次を待つ秒数 */
const FALLBACK_POLL_SEC = 2;
const RETRY_SEC = 10;

/**
 * PC の様子(ADR 0128 PR3)を、コアの GET /v1/system/vitals から定期的に読む。
 *
 * 軽さの約束(設計 ⑧「隠れたら止める」):
 * - enabled が false(歯車でオフ)なら一度も聞かない
 * - 窓が隠れている間(document.hidden。最小化・トレイにしまった)は止め、見えたらすぐ1回読む
 * - 間隔はコアの poll_sec(config.yaml の vitals.poll_sec)に従う。setInterval ではなく
 *   「答えが返ってから次を予約」にして、コアが遅いときに問い合わせが積み重ならないようにする
 */
export function useVitals(core: CoreInfo | null, enabled: boolean): Vitals | null {
  const [vitals, setVitals] = useState<Vitals | null>(null);

  useEffect(() => {
    if (!core || !enabled) return;
    let stopped = false;
    let timer: number | undefined;

    const schedule = (sec: number) => {
      window.clearTimeout(timer);
      if (stopped || document.hidden) return; // 隠れている間は予約しない(見えたら visible で再開)
      timer = window.setTimeout(() => void tick(), sec * 1000);
    };

    const tick = async () => {
      if (stopped || document.hidden) return;
      try {
        const v = await api<Vitals>(core, "/system/vitals");
        if (stopped) return;
        setVitals(v);
        schedule(v.poll_sec || FALLBACK_POLL_SEC);
      } catch {
        // コアが再起動中など。リングは前の値のまま、少し間をあけてやり直す
        schedule(RETRY_SEC);
      }
    };

    const onVisibility = () => {
      window.clearTimeout(timer);
      if (!document.hidden) void tick(); // 見えたらすぐ1回読む(古い数字を見せたままにしない)
    };

    document.addEventListener("visibilitychange", onVisibility);
    void tick();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [core, enabled]);

  // オフにしたら前の値は見せない(effect の中で消すと描画が1回増えるので、返すときに隠す)
  return core && enabled ? vitals : null;
}
