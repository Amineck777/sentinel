// フロントの単体テスト(Vitest)の設定。設計の健康診断 2026-11-30 の H3。
//
// ビルド用の vite.config.ts とは分けている。あちらは3ページの入口と開発サーバー用のプラグインを持つが、
// テストは画面を描かない純粋な計算(口パク・期間の帯・グラフの見た目・演出係の状態)だけを確かめるので要らない。
// three.js や Tauri を読む部品は Node で動かないことがあるので、まだ対象にしない。
import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["src/**/*.test.ts"],
    // DOM を使わない計算だけなので Node のまま(jsdom は入れない)
    environment: "node",
  },
});
