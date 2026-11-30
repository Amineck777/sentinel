# 26 DB を一番下の層に分ける

## 一言で

アプリ全体の DB(`sentinel.db`)の表の定義と移行が、名前の上では「記憶」の `memory/store.py` にあった。
これを `core/sentinel_core/db/` へ移し、**誰にも依存しない一番下の層**にした。SQL も版も変えていない。

## 背景

設計の健康診断(`docs/health/2026-11-30.md`)の M4。

- `memory/store.py` は 805 行。会話・観測ログの読み書きに加えて、記憶・感情・関係性の表を作る移行 SQL(版1〜17)を全部持っていた
- 声(`tts/`)は話者の設定を DB に保存するので、`memory` を読んでいた。声と記憶は関係ないのに、つながりができていた
- 次に足す機能(道具の呼び出し、Web 検索)の表も、このままだと `memory/` の中に足すことになる

## しくみ

```
sentinel_core/
├ db/                    一番下の層(sentinel_core のどのパッケージも読まない)
│ ├ migrations.py        表の定義。_V1〜_V17 と MIGRATIONS・SCHEMA_VERSION・split_statements
│ ├ store.py             Store(開く・移行・会話・観測ログ・kv)、now_iso、SchemaTooNewError
│ └ __init__.py          上の名前を外に出す(from sentinel_core.db import Store, now_iso)
├ token_budget.py        トークン数の見積もり(元 memory/budget.py)。何にも依存しない部品
├ memory/  emotion/  tts/  agent/  api/   → db を使う
└ memory/store.py        互換のための読み込み直しだけ(中身は db/ から)
```

### budget.py も動かした理由

`Store.recent_history_rows`(短期記憶: 直近の会話をトークン数の上限まで)は、`memory/budget.py` の `estimate_message_tokens` を使う。
`db/` から `memory/budget.py` を読むと、パッケージの単位で見て `db → memory → db` の循環になる(`scripts/arch_health.py` は `sentinel_core.db` のような2段目の名前でまとめて数える)。
`budget.py` は何も読まない小さな部品なので、`sentinel_core/token_budget.py` へ移して `db` も `memory` もそこを読むようにした。

ほかに考えた案は2つあった。

- **短期記憶の2つのメソッドだけ `memory` 側の子クラスに残す**: 「DB は表、記憶はどれだけ入れるかを決める」と分けられてきれいだが、`Store` が2つになって紛らわしい
- **トークン数の数え方を引数で渡す**: 呼ぶ側が全部変わる

どちらも変更が大きいので、一番小さい「部品を1つ動かす」にした。

### 版の差し替えが効く場所

テストには「古い版の DB を作ってから、新しい版へ上げる」ものが3つある。`MIGRATIONS` と `SCHEMA_VERSION` を `monkeypatch` で短くして古い DB を作る。

移す前は、移行する関数と `MIGRATIONS` が同じモジュールにあったので、そのモジュールを差し替えれば効いた。
移したあとは、`Store._migrate` が毎回 `migrations.MIGRATIONS` と `migrations.SCHEMA_VERSION` を**モジュールの属性として**読むようにした。
テストは `sentinel_core.db.migrations` を差し替える。

`from sentinel_core.db.migrations import MIGRATIONS` と名前で読んでしまうと、読んだ時点の値に固定される。そうなると差し替えが効かず、テストは古い DB を作れない。

## 前後を比べる

- 古い `memory/store.py` と新しい `migrations.py` の `MIGRATIONS` が、17 版とも文字列として同じ
- `Store` のメソッドを AST(コードの木)で比べた。違うのは、上の理由で読む場所を変えた `_migrate` だけ。`_statements` は `split_statements` という名前で `migrations.py` へ移った
- 古いコードと新しいコードで新しい DB を作り、表・索引の定義(`sqlite_master`)と版が同じ
- 既存のテスト 290 件、ruff、mypy strict が通る。arch_health の循環依存は 0 のまま
- 配布用の sidecar(PyInstaller で1つの exe にしたもの)は、CI の sidecar ジョブで起動を確かめる

## やってみる

```powershell
core\.venv\Scripts\python.exe -m pytest core\tests\test_store.py core\tests\test_memory_v1.py -q
```
```powershell
core\.venv\Scripts\python.exe scripts\arch_health.py
```

「循環依存」が「なし」のままになっている。

## ハマりどころ

- **パッケージの `__init__.py` からの循環。** `db/store.py` に `from sentinel_core.db import migrations` と書いたら、arch_health が `sentinel_core.db ⇄ sentinel_core.db.store` の循環を出した。
  `db/__init__.py` が `db/store.py` を読み、`db/store.py` がパッケージ(`sentinel_core.db`)を読む形に見えるため。実行時は問題ないが、
  `import sentinel_core.db.migrations as migrations` と書けば、モジュールを直接読む形になって消える
- **ruff が import の順番を直す。** import の行を機械的に書き換えたあと、`ruff check --fix` で並びを整えた。`db` は `emotion` や `memory` より前に来る

## 確認問題

1. `db/` を「誰にも依存しない一番下の層」にすると、何が良いか
2. `memory/budget.py` を `token_budget.py` へ移したのはなぜか。ほかにどんな案があったか
3. テストの `monkeypatch` が効くように、`Store._migrate` はどう書いたか
4. `from X import NAME` と `import X` で、差し替えの効き方が違うのはなぜか
5. 移す前と後で、何を比べて「中身が変わっていない」と確かめたか
