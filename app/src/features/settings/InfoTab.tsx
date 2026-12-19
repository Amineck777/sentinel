/**
 * 歯車の「情報」タブ(ADR 0126 PR1)。コア・LLM の接続の様子と、版、クレジット。
 * 変える値は無い(LLM の接続先などは config.yaml。場所は MAINTENANCE.md「歯車に出していない設定」)。
 */
import type { Health } from "../chat/types";

export function InfoTab(props: {
  coreState: "linked" | "connecting" | "error";
  health: Health | null;
}) {
  const { coreState, health } = props;
  return (
    <>
      <section>
        <h2>接続</h2>
        <dl className="settings__info">
          <dt>コア</dt>
          <dd>
            {coreState === "linked" ? "接続中" : coreState === "connecting" ? "接続待ち" : "エラー"}
          </dd>
          <dt>LLM</dt>
          <dd>{health?.llm_reachable ? "応答あり" : "未接続(オフライン応答)"}</dd>
          <dt>モデル</dt>
          <dd>{health?.chat_model ?? "-"}</dd>
          <dt>コアの版</dt>
          <dd>{health?.version ?? "-"}</dd>
        </dl>
        <p className="settings__note">
          LLM の接続先やモデルは設定ファイルで変えます(手入れ帳 MAINTENANCE.md)。
        </p>
      </section>

      <section>
        <h2>クレジット</h2>
        <p className="settings__note">
          声: VOICEVOX(使っている声のクレジットは「声」タブに出ます)。
          声を録音・公開するときは、その声のクレジット表記が必要です。
        </p>
      </section>
    </>
  );
}
