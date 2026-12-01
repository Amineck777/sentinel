# 28 同じ形の小さな関数を1つにまとめる

## 一言で

同じ中身の小さな関数が、別々のファイルに何度も書かれていた。どれも1か所に置き、使う側はそこを読むようにした。
**動きは変えていない**。エラーの文も1文字も変えていない。

| 何をする | 前 | 後 |
|---|---|---|
| LLM の返事から `{…}` を切り出して JSON として読む | `extractor`・`organizer`・`inferrer`・`topics` に 4 つ | `llm/json_reply.py` の `json_object(text, error)` |
| JSON の配列を入れた列(`source_message_ids` など)を読む | `recall`・`organizer`・`graph/base` に `_json_list` が 3 つ | `db/values.py` の `json_str_list` |
| 行の id を作る(`uuid4().hex`) | `db/store`・`graph/base`・`longterm/base` に 3 つ | `db/values.py` の `new_id` |
| 今の時刻(UTC の文字列) | `db/store` に `now_iso` と `_now` の 2 つ | `now_iso` だけ |
| 値を範囲に収める | `body`・`feelings`・`waves`・`relationship` に `_clamp` が 4 つ | `emotion/body.py` の `clamp` |

## 背景

設計の健康診断(`docs/health/2026-11-30.md`)の L1。どれも数行なので、1つずつなら困らない。
ただ、例えば LLM の返事の読み方を「最後の `}` ではなく対応する `}` まで」に直したくなったとき、4 か所を同じように直す必要がある。1か所直し忘れると、記憶づくりと整理で読み方が違う、という分かりにくい違いになる。

## しくみ

### 例外の型を引数で受け取る

4 つの読み方は、投げる例外の型だけが違っていた(`ExtractionError`・`OrganizeError`・`InferenceError`・`TopicError`)。
呼ぶ側の `except` はそれぞれの型を待っているので、共通の関数が別の型を投げると捕まらなくなる。そこで型を引数で渡す。

```python
data = json_object(text, OrganizeError)   # 読めなければ OrganizeError("JSON が見つかりません: …")
```

一番外側がオブジェクト(`dict`)かどうかの確かめ方は、使う側で違っていた(記憶づくりはエラーにする・ほかの3つは空の結果にする)。
なので `json_object` は形を見ずに値を返し、確かめるのはそれぞれに残した。

### 置き場所は「下の層」

- `json_object` は LLM の返事の話なので `llm/` に。`llm/` は記憶も感情も読まない
- `new_id` と `json_str_list` は DB に入れる値の話なので `db/` に(ノート 26 で一番下の層にした所)。記憶のグラフも長期記憶も、もともと `db` を読んでいる
- `clamp` は `emotion/body.py` に。`feelings` と `waves` はもともと `body` を読んでいたので、新しいつながりは `relationship → body` の1本だけ

どれも「上の層が下の層を読む」向きなので、循環依存は増えない(`scripts/arch_health.py` で 0 のまま)。

## 前後を比べる(差分テスト)

ノート 23 と同じやり方。古いパッケージを丸ごと横に置き、同じ入力を両方に与えて、返り値と例外(型と文)を比べた。

- LLM の返事の読み方 4 つ: 乱数で作った返事 2 万通り(正しい JSON・囲み付き・壊れた文字の並び)。古い方が例外を出したのは 4 万回近く。その文も全部同じ
- `extractor.parse` 全体: 3000 通り
- `json_str_list`: 空・壊れた値・配列でない値などを含む 200 通り余り
- `clamp`: 4 つの古い `_clamp` と、乱数の値と範囲で 12 万回

合わせて 20 万回で違いは 0。比べ方が弱くないことも、わざと変えた偽物で確かめた(エラー文を 81 文字にする・`rfind` を `find` にする・`clamp` に ×1.0000001 を掛ける。どれも違いが何千回も出た)。

## やってみる

```powershell
core\.venv\Scripts\python.exe -m pytest core\tests\test_small_helpers.py -q
```

エラー文の形(80 文字で切る・元の `JSONDecodeError` をつなぐ)、空や壊れた列、id の長さ、`clamp` の範囲を確かめる。

## ハマりどころ

- **よそから読ませる import は、消されるか拒まれる。** 最初は `graph/base.py` に `db` の `json_str_list` と `new_id` を読み、`graph/views.py` などには今までどおり `graph.base` 経由で読ませようとした。
  ところが `graph/base.py` の中で使っていない `json_str_list` は、`ruff check --fix` が「使っていない import」として消した。
  `new_id` は残ったが、mypy strict が「`graph.base` は `new_id` を公開していない」と止めた(ノート 22 の再エクスポート)。
  人を経由させず、使うファイルが `sentinel_core.db` から直接読むようにした
- **別名で残すか、名前を変えるか。** `_json_list` を `json_str_list as _json_list` と別名で読めば差分は小さい。でも名前が2つあると、検索で見つけにくい。呼ぶ所は 11 か所だけだったので、名前を変えた
- **長い行。** 名前が `_json_list` → `json_str_list` で3文字長くなり、1行が 100 文字を超えた所があった。いったん変数に入れて2行にした

## 確認問題

1. 4 つの読み方の共通の関数に、例外の型を引数で渡したのはなぜか
2. `json_object` が「一番外側が dict か」を確かめないのはなぜか
3. `new_id` を `db/` に、`clamp` を `emotion/body.py` に置いたのはなぜか
4. 差分テストで、古い方が例外を出した場合は何を比べたか
