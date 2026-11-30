# 設計の健康診断(Architecture Health Report)

コードベースの構造を定期的に測り、設計の原則に照らして評価し、直す順番を決めるための置き場。
診断は履歴として残し、前回と比べて「良くなったか・悪くなったか」を数字で見る。

| ファイル | 中身 |
|---|---|
| `YYYY-MM-DD.md` | その日の診断レポート(総合評価・原則ごとの評価・負債の一覧・改善計画・前回との差) |
| `metrics/YYYY-MM-DD.json` | その日の計測値(`scripts/arch_health.py --save` が書く。手で直さない) |

## 診断のやり方

1. 計測する(リポジトリ直下で。Windows は1行ずつ)
   ```powershell
   core\.venv\Scripts\python.exe scripts\arch_health.py --save
   ```
   画面に要約と、前回の記録との差が出る。`docs/health/metrics/<今日>.json` ができる
2. いつもの検査を回す(`/sentinel-check`。ruff・mypy・pytest・ESLint・Prettier・ビルド)
3. 必要なら専用ツールで深掘りする(どれも任意。入れなくても 1 は動く)
   - Python: `radon cc -s -n C sentinel_core`(複雑度)、`vulture sentinel_core`(使っていないコード)、
     `deptry .`(依存の過不足)、`pytest --cov=sentinel_core`(テストの網羅率。要 pytest-cov)
   - フロント: `npx madge --circular --extensions ts,tsx src`(循環依存)、`npx knip`(使っていない export)、
     `npx jscpd src`(重複)
4. 前回のレポートを複製して `YYYY-MM-DD.md` を作り、数字と評価を書き換える。
   「前回からの変化」の節に、直した項目と新しく見つかった項目を書く

目安: 大きな機能(ADR 1本分)を入れ終わったとき、またはリファクタリングの区切りごと。

## スコアの決まり

- 1〜5 の5段階(5 = 問題なし、3 = 直すべき所がはっきりある、1 = 変更のたびに壊れる)
- **スコアは参考値。** 必ず「根拠」の列に、計測値かコードの具体的な場所を書く。根拠を書けない項目は「未評価」
- 原則に形式的に合っているかではなく、「変更しやすいか・壊れにくいか」で付ける。
  たとえば `api/app.py` は依存の数が多いが、組み立ての場所(composition root)なので減点しない

## 計測スクリプトの注意

- `scripts/arch_health.py` は標準ライブラリだけで動く。radon・jscpd より粗いが、どの PC でも同じ数字になる
- 複雑度は McCabe の近似(分岐の数 + 1)。radon とは数え方が少し違う(radon の値の方が少し大きく出る)
- 重複は「空行・コメント・import を除いた連続8行が、別の場所にそのまま現れる」窓の数。言い換えたコピーは見つけられない
- 計算の仕方を変えたら、スクリプトの `METRICS_VERSION` を上げる。版が違う記録どうしの差は参考程度にする
- しきい値(大きすぎるファイル 600 行、関数 80 行・複雑度 15、クラスのメソッド 25)は、スクリプトの先頭で変えられる
