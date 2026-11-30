# 22 大きなクラスを Mixin で複数ファイルに分ける

## 一言で

1,855 行・1ファイルだった `core/sentinel_core/memory/graph.py` を、`graph/` フォルダ(パッケージ)の10ファイルに分けた。
**外から見た形は1文字も変えない**ことを目標にして、`MemoryGraph` のメソッドは Mixin(クラスの一部分だけを持つ部品クラス)ごとのファイルへ、そのまま移した。
テスト 288 件は1行も直さず通り、網羅率も同じ(graph の未実行 25 行のまま)。

## 背景

- 設計の健康診断(`docs/health/2026-11-30.md`)の H2「中心のクラスを責務ごとに分ける」の1本目
- `graph.py` は、変更の記録と取り消し・名寄せ・提案の決定・移り変わり・グラフ表示・参照履歴が1ファイルにあり、1つの直しで読む範囲が広かった
- 使う側が多い:`from sentinel_core.memory.graph import X` と、`from sentinel_core.memory import graph` → `graph.X` の形が、本体に12か所とテスト多数。import のパスが変わると全部直すことになる
- なので目標は「**顔は同じ・中身を分ける**」。1ファイル1PR、移すだけの PR とロジックを直す PR を混ぜない

## しくみ

### 1. graph.py をフォルダにして、名前を出し直す

`graph.py` を `graph/` に変えると、`import sentinel_core.memory.graph` は `graph/__init__.py` を読む。
そこで `__init__.py` が各ファイルから名前を import し直し(**再エクスポート / re-export**)、`MemoryGraph` もここで組み立てる。
使う側から見ると、ファイルが1つでもフォルダでも同じに見える。

### 2. どの Mixin がどのファイルか

| ファイル | 中身 | 層 |
|---|---|---|
| `base.py` | 表と列の決まり、エラー(`GraphError` など)、`new_id`、`connect`、`Batch`、`aliases_of`、小さな道具 | 土台 |
| `dates.py` | 日付と時間(`normalize_when`、`local_day`、`node_status`、有効期間) | 低 |
| `revisions.py` | 行の読み書きと変更の記録(`tracked`、`record`、`snapshot`、`sync_node`、`_revert`) | 低 |
| `links.py` | 線(エッジ)と「もの」の書き込み(`add_edge`、`upsert_entity`、`name_keys`) | 低 |
| `views.py` | `ViewsMixin`:グラフ、一覧、詳細(移り変わり)、参照履歴。一番大きい(327 行) | 窓 |
| `history.py` | `HistoryMixin`:変更の一覧 `changes`、元に戻す `undo` | 窓 |
| `edits.py` | `EditsMixin`:`edit`、`set_status`、`archive`、`confirm`、`judge_edge` | 窓 |
| `proposals.py` | `ProposalsMixin`:提案の一覧・決定・開き直し | 窓 |
| `purge.py` | `PurgeMixin`:完全に削除(`purge_preview`、`purge`) | 窓 |
| `__init__.py` | 再エクスポート、`MemoryGraph`(起動時の `reconcile` と `backfill_links` だけ持つ) | 組み立て |

`MemoryGraph` は `class MemoryGraph(ViewsMixin, EditsMixin, ProposalsMixin, HistoryMixin, PurgeMixin)`。
各 Mixin は `self._path`(DB のパス)だけに頼る作りで、クラス本体に `_path: Path` と型だけ書いてある(mypy に「この属性がある」と教える)。

### 3. 層を一方向にする

```
base → dates → revisions → links → 窓の操作(views / history / edits / proposals / purge)
```

下の層は上を import しない。これで循環 import(AがBを、BがAを読む)が起きない。

### 4. 選ばなかった案

- **案A:中身を関数にして、`MemoryGraph` のメソッドは1行で呼ぶだけ**:引数の並びを2か所に書くことになり、直すたびにずれる
- **案B:`graph.py` を残して横に helper ファイルを置く**:「書き込みは必ずグラフの係を通す」という決まりの境目がぼやける
- **Mixin**:メソッドを**1文字も変えず**に移せるのが決め手。`self.xxx()` の呼び方も変わらない

### 5. 手で切り貼りしない

コメントや引数の既定値の取りこぼしは、手作業だと気づけない。そこで小さなスクリプトで行の範囲ごと移し、
移す前(`c57c8c5` の `graph.py`)と後で、各関数・メソッドを **AST(構文木。コードの構造をデータにしたもの)** で比べ、全部一致を確かめた。
ファイル内の import 文だけが新しく書いたもの。

## やってみる

リポジトリ直下で、1行ずつ。

```powershell
core\.venv\Scripts\python.exe scripts\arch_health.py
core\.venv\Scripts\python.exe -m pytest core\tests -q
```

- arch_health:「大きすぎるクラス」が 3 → 2、「大きすぎるファイル」が 6 → 5 になっている。graph の最大は `views.py` の 327 行
- pytest:288 件がテストを直さずに通る
- 昔の形を見るには `git show c57c8c5:core/sentinel_core/memory/graph.py`

## ハマりどころ

### 1. 層の循環

`snapshot`(`revisions.py`)が `aliases_of` を使い、`upsert_entity`(`links.py`)が `tracked`(`revisions.py`)を使う。
`aliases_of` を `links.py` に置くと **revisions ⇄ links の循環**になる。
対処:`aliases_of` と `_ENTITY_IN` を土台の `base.py` に下ろし、上の一方向の並びにした。

### 2. Mixin どうしの呼び出しを mypy は知らない

`reopen_proposal`(提案を開き直す)は `self.undo()` を呼ぶ。`undo` は別の Mixin(`HistoryMixin`)にあるので、mypy は「そんなメソッドは無い」と言う。
対処:`class ProposalsMixin(HistoryMixin)` と、使う側を子にした。
その結果、`MemoryGraph` の親の並びは **`ProposalsMixin` を `HistoryMixin` より前**に書く必要がある。逆にすると、Python が
「MRO(Method Resolution Order。メソッドを探す順番)を決められない」という `TypeError` を出す(子が親より後ろに来る並びは矛盾するため)。

### 3. mypy strict は「暗黙の再エクスポート」を許さない

mypy の strict には `no_implicit_reexport` が入っている。`__init__.py` で import しただけの名前は「外に出していない」扱いで、
`from sentinel_core.memory.graph import X` が型検査で怒られる。
対処:`__init__.py` に **`__all__`**(`from ... import *` や型検査に「この名前が公開だ」と伝える文字列のリスト)を書き、公開名を並べた。
新しく公開したい名前を足したら、`__all__` にも足すこと。

### 4. 先頭に `_` のついた名前

`_json_list` など `_` 始まりの名前も、各 Mixin のファイルが `base.py` から直接 import している。
`__all__` に載せたのは外から使う名前だけ(`__init__.py` で `_json_list` は import しているが `__all__` には無い)。

## 2本目: 長期記憶(LongTermStore)

`core/sentinel_core/memory/longterm.py`(1,296 行・40 メソッド)も、同じやり方で `longterm/` の 11 ファイルに分けた。
graph と違う点が1つある。

**Mixin がみな DB の接続(`_tx`・`_vec_tx`)を使う。** graph の Mixin は `self._path` しか使わないので、
`_path: Path` と型だけ書けば足りた。長期記憶では接続の作り方(sqlite-vec を読み込めたかを覚えておく `_vec_ok` も含む)を
各 Mixin が呼ぶので、`base.py` に土台のクラス `StoreBase`(`__init__`・`_tx`・`_vec_tx`)を置き、すべての Mixin をその子にした。

```
StoreBase(base.py)
 ├ JobsMixin(jobs.py)        記憶にしていない発言、記憶づくりの記録、作り直し(reset_derived)
 ├ SavingMixin(saving.py)    記憶づくりの結果を保存(出来事・事実・もの・訂正・キャラ自身の事実)
 ├ ReadingMixin(reading.py)  一覧、プロンプト用の事実、関係をたどる(links)
 ├ SemanticMixin(semantic.py)意味の検索、重複のまとめ、意味が近い線
 ├ InferenceMixin(inference.py)関係の推測の候補、整理係の候補探し(close_pairs)
 └ KeywordsMixin(keywords.py)キーワード検索
LongTermStore(__init__.py) = 上の6つを並べただけ
```

全員の親が同じ `StoreBase` なので、ひし形の継承(親が共通の Mixin を何本も並べる)になるが、Python の MRO は
共通の親を一番最後に1回だけ置くので問題ない。メソッドを呼び合うのは同じ Mixin の中だけ(`link_similar` → `search_vector` など)にした。

クラスの外の道具は、形(`models.py`)・ベクトルと距離(`vectors.py`)・文の扱い(`text.py`)に分けた。
ファイル名を `keyword.py`・`types.py` にしなかったのは、Python の標準ライブラリに同じ名前があり、読む人が迷うため。

結果: arch_health の「大きすぎるクラス」2 → 1、「大きすぎるファイル」5 → 4。

## 3本目: 疑似感情の係(AffectEngine)

`core/sentinel_core/emotion/engine.py`(1,110 行・39 メソッド)を `emotion/engine/` の 6 ファイルに分けた。これで H2 は終わり。

ここでは土台を**2段**にした。発言を受ける処理(`on_turn` など)も、状態を読む処理(`snapshot` など)も、気持ちタブ(`history` など)も、
同じ「状態の読み書き」(`_load`・`_with_drift`・`_relation`・`_record` …)を使うため。

```
EngineBase(base.py)      DB の場所・時計・キャラごとの体の設定(_db・_params)
 └ StateStore(state.py)  体・気持ち・関係性の状態の読み書き(低い層)
    ├ EventsMixin(events.py)出来事を受けて動かす: on_turn・on_break・on_reply・feel・pulse
    ├ ViewsMixin(views.py)  今を読む: inner_state・mood・snapshot・relationship
    └ TabMixin(tab.py)      気持ちタブ: history・undo・redo・reset
AffectEngine(__init__.py) = 上の3つを並べただけ
```

健康診断では「関係性(信頼・親しさの変更と履歴・取り消し)を別のクラスへ」と書いていた。関係性を変える `_change_relation` は
発言のとき(`on_turn`)と区切りのとき(`on_break`)の両方から呼ばれ、取り消し(`_flip`)とも同じ表を触る。
クラスを別にすると、渡し合う引数(接続・時刻・体の設定)が増えるので、今回は「低い層(state.py)に置き、使う側は Mixin」にとどめた。
どこに何があるかは、ファイル名で分かるようになった。

残したもの: 行を dict にする処理の重複(健康診断で 14 窓)と、`on_turn` の複雑さ(19)。移すだけの PR に、ロジックの直しを混ぜないため。
複雑な関数の手直し(M1)で扱う。

結果: arch_health の「大きすぎるクラス」1 → 0、「大きすぎるファイル」4 → 3(残りは `memory.css`・`memory/store.py`・`memory/organizer.py`)。

## 確認問題

1. `graph.py` をフォルダにしても、`from sentinel_core.memory.graph import MemoryGraph` が動くのはなぜか。
2. 案A(関数にして1行で呼ぶ)を選ばなかった理由は何か。
3. `aliases_of` を `links.py` ではなく `base.py` に置いたのはなぜか。
4. `MemoryGraph` の親の並びで `ProposalsMixin` を `HistoryMixin` より前にする理由と、逆にしたときのエラーは何か。
5. `__all__` を書かないと、mypy strict でどんなことが起きるか。
6. 長期記憶の Mixin が、graph のように `_path: Path` と書くだけでは足りず、`StoreBase` を親にしたのはなぜか。
7. 疑似感情の係で、土台を `EngineBase` と `StateStore` の2段にしたのはなぜか。
