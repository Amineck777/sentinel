"""DB の表の定義と版(PRAGMA user_version)ごとの移行 SQL。

- 版を上げるときは MIGRATIONS の末尾に追加するだけ。既存の項目は書き換えない
- 当てる側(版の確認・退避・1版ずつのトランザクション)は db/store.py の Store._migrate
- 2026-11-30 の設計の健康診断 M4 で memory/store.py から移した(中身は同じ)
"""

from __future__ import annotations

# 版1: Phase 1 のスキーマ。導入前のDB(user_version=0)にも IF NOT EXISTS で安全に適用できる
_V1 = """
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  title TEXT,
  character_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  archived INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id),
  role TEXT NOT NULL CHECK(role IN ('user','assistant','tool','system')),
  content TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, created_at);
"""

# 版2: アプリの状態(最後に選んだキャラなど)。
# 設定ファイルはユーザーが書くもの、こちらはアプリが書くもの
_V2 = """
CREATE TABLE IF NOT EXISTS kv (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
"""

# 版3: 発言ごとに、どのモデルが生成したかを残す(assistant のみ。user は NULL)。
# 会話を後で学習データにするとき、モデルの版を混ぜないように選り分けるため
_V3 = """
ALTER TABLE messages ADD COLUMN model TEXT
"""

# 版4: 記憶 v1 の土台(ADR 0116)。
# - 発言ごとに、どのキャラとの会話かを残す(出来事をキャラ別に思い出すため)。
#   既存の発言は、そのセッションのキャラで埋める
# - セッションを「キャラごとの最新」で引くための索引(再起動後に会話を続けるため)
# - turn_logs: 返答1回ごとの自己観測ログ(E.V.A. 仕様 v0.2 §4.1)。
#   どのモデル・人格の版で、何を思い出し、何秒かかったかを残し、後から評価に使う
_V4 = """
ALTER TABLE messages ADD COLUMN character_id TEXT;
UPDATE messages SET character_id =
  (SELECT s.character_id FROM sessions s WHERE s.id = messages.session_id);
CREATE INDEX IF NOT EXISTS idx_sessions_character ON sessions(character_id, updated_at);
CREATE TABLE IF NOT EXISTS turn_logs (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  message_id TEXT,
  character_id TEXT,
  model TEXT,
  persona_hash TEXT,
  prompt_version TEXT,
  recalled_ids TEXT NOT NULL DEFAULT '[]',
  started_at TEXT NOT NULL,
  first_token_ms INTEGER,
  total_ms INTEGER,
  prompt_tokens_est INTEGER,
  prompt_tokens INTEGER,
  completion_tokens INTEGER,
  error TEXT
);
CREATE INDEX IF NOT EXISTS idx_turn_logs_session ON turn_logs(session_id, started_at)
"""

# 版5: 長期記憶(ADR 0116 の PR2)。どれも messages(原文)から作る二次記録で、作り直せる
# - episodes: 出来事。会話のまとまり1つにつき1件。キャラ別に思い出す(論点5)
#   pad_* は将来の疑似感情用に空で用意しておく(ロードマップ §5 のエピソード初版スキーマ)
# - facts: マスターについての事実。全キャラで共有する。訂正は上書きせず、
#   古い方を superseded にして superseded_by で新しい方を指す(論点6)
# - memory_fts: キーワード検索の索引(FTS5 の trigram。日本語を3文字ずつ区切って引く)
# - memory_jobs: 記憶づくりの記録。どの発言(rowid の範囲)まで記憶にしたかの目印も兼ねる
_V5 = """
CREATE TABLE IF NOT EXISTS episodes (
  id TEXT PRIMARY KEY,
  character_id TEXT,
  session_id TEXT NOT NULL,
  started_at TEXT NOT NULL,
  ended_at TEXT NOT NULL,
  summary TEXT NOT NULL,
  importance REAL NOT NULL DEFAULT 0.5,
  source_message_ids TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','forgotten')),
  pad_valence REAL,
  pad_arousal REAL,
  pad_dominance REAL,
  extractor_model TEXT,
  schema_version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_episodes_character ON episodes(character_id, ended_at);
CREATE TABLE IF NOT EXISTS facts (
  id TEXT PRIMARY KEY,
  category TEXT NOT NULL,
  content TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'fact' CHECK(kind IN ('fact','inference')),
  confidence REAL NOT NULL DEFAULT 0.5,
  importance REAL NOT NULL DEFAULT 0.5,
  pinned INTEGER NOT NULL DEFAULT 0,
  expires_at TEXT,
  source_message_ids TEXT NOT NULL DEFAULT '[]',
  source_character_id TEXT,
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','superseded','forgotten')),
  superseded_by TEXT,
  extractor_model TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_facts_status ON facts(status, importance);
CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
  text, item_type UNINDEXED, item_id UNINDEXED, tokenize='trigram'
);
CREATE TABLE IF NOT EXISTS memory_jobs (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  character_id TEXT,
  from_rowid INTEGER NOT NULL,
  to_rowid INTEGER NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('done','skipped','failed')),
  model TEXT,
  n_episodes INTEGER NOT NULL DEFAULT 0,
  n_facts INTEGER NOT NULL DEFAULT 0,
  n_corrections INTEGER NOT NULL DEFAULT 0,
  started_at TEXT NOT NULL,
  duration_ms INTEGER,
  error TEXT
);
CREATE INDEX IF NOT EXISTS idx_memory_jobs_session ON memory_jobs(session_id, to_rowid)
"""

# 版6: 意味の検索用の埋め込み(ADR 0116 の PR3)。出来事・事実の文を数字の並び(ベクトル)にしたもの。
# 埋め込みモデルごとに数字の並びが違うので model も残す(モデルを替えたら作り直す)。
# embedding は float32 を詰めた BLOB(sqlite-vec の形式)。これも作り直せる二次記録
_V6 = """
CREATE TABLE IF NOT EXISTS memory_embeddings (
  item_type TEXT NOT NULL,
  item_id TEXT NOT NULL,
  model TEXT NOT NULL,
  dim INTEGER NOT NULL,
  embedding BLOB NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (item_type, item_id)
)
"""

# 版7: 記憶のグラフの土台(記憶のグラフ化 設計書 v0.1 の段階1)。
# - mem_nodes: グラフの点。事実・出来事と同じ id の行を作り、グラフとしての共通の列を持つ
#   (中身の正は facts / episodes のまま。そろえるのは memory/graph/ の役目)。
#   origin は確かさの区別: stated(本人が言った)/ extracted(LLM が会話から取り出した)/
#   inferred(LLM の推測)/ confirmed(マスターが確かめた・直した)
# - mem_edges: グラフの線(関係)。段階1では「新しい版が古い版を置き換える」(supersedes)だけ
# - mem_aliases: 別名(段階3の名寄せ用。表だけ先に作る)
# - mem_revisions: 変更の記録。変更前と変更後を JSON で残し、batch_id でまとめて取り消せる
# - mem_deletions: 完全に削除した印。中身(文)は残さず、種類と ID と日時だけ
# 最後に、今ある事実・出来事からノードを作り、置き換えの鎖を supersedes の線にする
_V7 = """
CREATE TABLE IF NOT EXISTS mem_nodes (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  label TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'extracted'
    CHECK(origin IN ('stated','extracted','inferred','confirmed')),
  confidence REAL NOT NULL DEFAULT 0.5,
  importance REAL NOT NULL DEFAULT 0.5,
  status TEXT NOT NULL DEFAULT 'active',
  character_id TEXT,
  valid_from TEXT,
  valid_to TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mem_nodes_kind ON mem_nodes(kind, status);
CREATE TABLE IF NOT EXISTS mem_edges (
  id TEXT PRIMARY KEY,
  src TEXT NOT NULL,
  dst TEXT NOT NULL,
  type TEXT NOT NULL,
  weight REAL NOT NULL DEFAULT 1.0,
  confidence REAL NOT NULL DEFAULT 1.0,
  origin TEXT NOT NULL DEFAULT 'extracted'
    CHECK(origin IN ('stated','extracted','inferred','confirmed')),
  status TEXT NOT NULL DEFAULT 'active',
  evidence TEXT NOT NULL DEFAULT '[]',
  rationale TEXT,
  valid_from TEXT,
  valid_to TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mem_edges_src ON mem_edges(src, type);
CREATE INDEX IF NOT EXISTS idx_mem_edges_dst ON mem_edges(dst, type);
CREATE TABLE IF NOT EXISTS mem_aliases (
  node_id TEXT NOT NULL,
  alias TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (node_id, alias)
);
CREATE TABLE IF NOT EXISTS mem_revisions (
  id TEXT PRIMARY KEY,
  batch_id TEXT NOT NULL,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  item_type TEXT NOT NULL,
  item_id TEXT NOT NULL,
  before_json TEXT,
  after_json TEXT,
  reason TEXT,
  created_at TEXT NOT NULL,
  undone_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_mem_revisions_item ON mem_revisions(item_id);
CREATE INDEX IF NOT EXISTS idx_mem_revisions_batch ON mem_revisions(batch_id);
CREATE TABLE IF NOT EXISTS mem_deletions (
  id TEXT PRIMARY KEY,
  item_type TEXT NOT NULL,
  item_id TEXT NOT NULL,
  n_messages INTEGER NOT NULL DEFAULT 0,
  deleted_at TEXT NOT NULL
);
INSERT OR IGNORE INTO mem_nodes
  (id,kind,label,origin,confidence,importance,status,character_id,created_at,updated_at)
  SELECT id, 'fact', content, CASE kind WHEN 'inference' THEN 'inferred' ELSE 'extracted' END,
         confidence, importance, status, source_character_id, created_at, updated_at
  FROM facts;
INSERT OR IGNORE INTO mem_nodes
  (id,kind,label,origin,confidence,importance,status,character_id,valid_from,valid_to,
   created_at,updated_at)
  SELECT id, 'episode', summary, 'extracted', 1.0, importance, status, character_id,
         started_at, ended_at, created_at, created_at
  FROM episodes;
INSERT INTO mem_edges(id,src,dst,type,origin,evidence,rationale,created_at,updated_at)
  SELECT lower(hex(randomblob(16))), superseded_by, id, 'supersedes', 'extracted', '[]',
         '移行時に、置き換えの記録(superseded_by)から作った', updated_at, updated_at
  FROM facts WHERE superseded_by IS NOT NULL
"""

# 版8: 記憶のグラフの段階2。意味の近い記憶どうしの線(similar_to)を、どの埋め込みモデルで
# 張り終えたかの印。埋め込みモデルを替えたら張り直す(記憶ごとに一度だけ近いものを探すため)
_V8 = """
ALTER TABLE mem_nodes ADD COLUMN linked_model TEXT
"""

# 版9: 記憶のグラフの段階3。関係の推測(LLM)を済ませた印。値は候補探しに使った埋め込みモデル名
# (埋め込みモデルを替えると候補が変わるので、推測し直す)。記憶ごとに一度だけ近い記憶との関係を
# 聞き、同じ組を何度も聞かない
_V9 = """
ALTER TABLE mem_nodes ADD COLUMN inferred_model TEXT
"""

# 版10: 記憶のグラフの段階4。返答ごとに「どの記憶を、なぜ思い出したか」を残す(参照履歴)。
# - turn_logs.query_message_id: 思い出す手がかりにしたマスターの発言(挨拶なら NULL)
# - recall_traces: system に入れた記憶1件につき1行。slot は入った枠
#   (fixed = 固定枠 / search = 話題の検索 / related = 関係をたどって)。
#   related のときは、どの記憶(seed_id)から、どの線(edge_ids)を通ったか。
#   同じ人・ものを経由したときは、その「もの」を via_id に残す。
#   中身の文は持たない(ID だけ)。完全に削除した記憶の行は消す
_V10 = """
ALTER TABLE turn_logs ADD COLUMN query_message_id TEXT;
CREATE TABLE IF NOT EXISTS recall_traces (
  turn_id TEXT NOT NULL,
  position INTEGER NOT NULL,
  item_type TEXT NOT NULL,
  item_id TEXT NOT NULL,
  slot TEXT NOT NULL,
  score REAL,
  seed_id TEXT,
  via_id TEXT,
  edge_type TEXT,
  edge_ids TEXT NOT NULL DEFAULT '[]',
  PRIMARY KEY (turn_id, position)
);
CREATE INDEX IF NOT EXISTS idx_recall_traces_item ON recall_traces(item_id)
"""

# 版11: 記憶のグラフの段階5(自分で整理する)。整理係が出した提案と、整理係を動かした記録。
# - mem_proposals: 記憶の組1つにつき1行(a_id < b_id にそろえる)。LLM に一度聞いた組は、
#   結果が「何もなし」(status = clear)でも行を残し、同じ組を二度と聞かない。
#   kind: merge(同じこと・同じ人やもの)/ conflict(食い違い。事実だけ)/ none(何もなし)
#   status: pending(未決)/ held(保留)/ approved(承認)/ rejected(却下)/ clear(提案なし)
#   keep_id: LLM が「残す方」とした記憶。batch_id: 承認したときの変更(取り消しに使う)
# - mem_organize_runs: 整理係を1回動かすごとに1行(いつ・どのモデルで・何件・止めた理由)
_V11 = """
CREATE TABLE IF NOT EXISTS mem_proposals (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  item_type TEXT NOT NULL,
  a_id TEXT NOT NULL,
  b_id TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  keep_id TEXT,
  reason TEXT,
  distance REAL,
  model TEXT,
  run_id TEXT,
  batch_id TEXT,
  created_at TEXT NOT NULL,
  decided_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_mem_proposals_pair ON mem_proposals(a_id, b_id);
CREATE INDEX IF NOT EXISTS idx_mem_proposals_status ON mem_proposals(status, created_at);
CREATE TABLE IF NOT EXISTS mem_organize_runs (
  id TEXT PRIMARY KEY,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL DEFAULT 'running',
  trigger TEXT,
  model TEXT,
  counts TEXT NOT NULL DEFAULT '{}',
  error TEXT
)
"""

# 版12: 記憶のグラフの段階5(後半)。古い記憶の「しまい込み」と、話題のまとまり。
# - facts / episodes の archived_at: しまった日時(NULL = しまっていない)。しまった記憶は
#   status は active のまま(話題がはっきり合えば検索で思い出す)。ノードの status は archived にし、
#   固定枠・関係をたどる思い出し・グラフ・整理の候補からは外す。
#   status の CHECK を変えずに済む(SQLite は CHECK を後から変えられず、表の作り直しになる)
# - mem_topics: 話題のまとまり(NetworkX で見つけ、LLM が名前を付ける)。整理のたびに作り直す
#   二次記録。color は画面の色の番号(前回と同じまとまりなら同じ色のまま)
# - mem_topic_members: どの点がどの話題か(1つの点は1つの話題だけ)。rank は話題の中の中心さの順
_V12 = """
ALTER TABLE facts ADD COLUMN archived_at TEXT;
ALTER TABLE episodes ADD COLUMN archived_at TEXT;
CREATE TABLE IF NOT EXISTS mem_topics (
  id TEXT PRIMARY KEY,
  label TEXT NOT NULL,
  size INTEGER NOT NULL,
  color INTEGER,
  named_by TEXT NOT NULL DEFAULT 'llm',
  model TEXT,
  run_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mem_topic_members (
  node_id TEXT PRIMARY KEY,
  topic_id TEXT NOT NULL,
  rank INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_mem_topic_members_topic ON mem_topic_members(topic_id, rank)
"""

# 版13: 記憶のグラフの段階6(時間)。事実の有効期間。
# - valid_from: いつから正しいか("YYYY" / "YYYY-MM" / "YYYY-MM-DD"。NULL = 覚えた日から・分からない)
# - valid_to: いつまで正しかったか。状況が変わって古い版になった事実にだけ入る
#   (「Python を勉強中」→「Python を習得した」)。間違いだった(訂正された)古い版は NULL のまま。
#   expires_at(予定・約束の期限)とは別。予定は「その日を過ぎたら要らない」、
#   valid_to は「その日まで本当だった」
_V13 = """
ALTER TABLE facts ADD COLUMN valid_from TEXT;
ALTER TABLE facts ADD COLUMN valid_to TEXT
"""

# 版14: 疑似感情の体の層(ADR 0118 §1・§9)。
# - affect_state: キャラごとに1行。睡眠圧の最後の記録(pressure と、その時刻 = 最後に会話した
#   時刻)と、長期の揺らぎ(基準点のずれ。JSON。PR5 で使う)
# - affect_pulses: 出来事によるホルモンの一時的な上げ下げ。amount は効きやすさを掛けたあとの量。
#   emotion_id はそのパルスを出した気持ち(PR2。取り消すときに一緒に打ち消すため)。
#   status は active / undone。効き終わったものは engine/ が捨てる(48時間分は線を描くため残す)
_V14 = """
CREATE TABLE IF NOT EXISTS affect_state (
  character_id TEXT PRIMARY KEY,
  sleep_pressure REAL,
  sleep_at TEXT,
  drift TEXT NOT NULL DEFAULT '{}',
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS affect_pulses (
  id TEXT PRIMARY KEY,
  character_id TEXT NOT NULL,
  hormone TEXT NOT NULL,
  amount REAL NOT NULL,
  half_life_min REAL NOT NULL,
  at TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT '',
  emotion_id TEXT,
  status TEXT NOT NULL DEFAULT 'active'
);
CREATE INDEX IF NOT EXISTS idx_affect_pulses_char ON affect_pulses(character_id, at)
"""

# 版15: 疑似感情の気持ち(ADR 0118 §3・§4・§9)。
# - affect_feelings: 気持ち1件ずつ。intensity は生まれたときの強さ(感じやすさを掛けたあと)で、
#   読むときに半減期で薄れさせる。target は向かう相手の名前(PR4 で記憶グラフのノード ID も持つ)。
#   source は rule:ルール名 / tag:感情タグ / manual / extract。
#   status は active / undone(PR6 の取り消し)
# - affect_state.streak_start: 休みなく話し続けている区間の始まり(長い作業の心配に使う)
# - turn_logs.affect: そのターンの体と気持ちの要約(JSON)。数値の調整と評価に使う
_V15 = """
CREATE TABLE IF NOT EXISTS affect_feelings (
  id TEXT PRIMARY KEY,
  character_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  intensity REAL NOT NULL,
  half_life_min REAL NOT NULL,
  at TEXT NOT NULL,
  target TEXT,
  target_node_id TEXT,
  reason TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT '',
  message_id TEXT,
  status TEXT NOT NULL DEFAULT 'active'
);
CREATE INDEX IF NOT EXISTS idx_affect_feelings_char ON affect_feelings(character_id, at);
ALTER TABLE affect_state ADD COLUMN streak_start TEXT;
ALTER TABLE turn_logs ADD COLUMN affect TEXT
"""

# 版16: 疑似感情の関係性と、会話の区切りの判定(ADR 0118 PR4)
# - affect_state.trust / closeness: 信頼と親しさ(0〜1。初期 0.5 / 0.3)。今の値
# - relationship_events: 信頼・親しさの変化1回ずつ(変化量・変化後の値・理由・出どころ・節目)。
#   status は active / undone(PR6 の取り消し)。1日の上限はここを足して確かめる
# - episodes.kind: normal / milestone(関係の節目)
# - affect_feelings.episode_id: 区切りの判定で生まれた気持ちが、どの出来事のものか
_V16 = """
ALTER TABLE affect_state ADD COLUMN trust REAL NOT NULL DEFAULT 0.5;
ALTER TABLE affect_state ADD COLUMN closeness REAL NOT NULL DEFAULT 0.3;
CREATE TABLE IF NOT EXISTS relationship_events (
  id TEXT PRIMARY KEY,
  character_id TEXT NOT NULL,
  at TEXT NOT NULL,
  d_trust REAL NOT NULL DEFAULT 0,
  d_closeness REAL NOT NULL DEFAULT 0,
  trust_after REAL NOT NULL,
  closeness_after REAL NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT '',
  episode_id TEXT,
  message_id TEXT,
  milestone TEXT,
  status TEXT NOT NULL DEFAULT 'active'
);
CREATE INDEX IF NOT EXISTS idx_relationship_events_char ON relationship_events(character_id, at);
ALTER TABLE episodes ADD COLUMN kind TEXT NOT NULL DEFAULT 'normal';
ALTER TABLE affect_feelings ADD COLUMN episode_id TEXT
"""

# 版17: エヴァ自身の事実と長期の揺らぎ(ADR 0118 PR5)
# - facts.subject: master(マスターについて)/ self(キャラ自身について。source_character_id のキャラ)
# - affect_state.drift_at: 長期の揺らぎ(drift)を最後に見直した時刻
_V17 = """
ALTER TABLE facts ADD COLUMN subject TEXT NOT NULL DEFAULT 'master';
ALTER TABLE affect_state ADD COLUMN drift_at TEXT
"""

# 版18: ツールの実行の記録(仕様 §6 の tool_calls。ADR 0119 のネット検索で作った)
# - arguments: ツールに渡した引数(JSON。検索語・URL など、外へ出たもの)
# - result: 結果の短い要約(JSON。URL とタイトル・使った抜粋など。ページ本文の全文は残さない)
# - risk: read / write / destructive / external_send(tools/base.py の Risk)
# - status: ok / error / blocked(承認が要るので実行しなかった)
# - tainted: 実行した時点で、そのターンに外部の文が入っていたか(1 = 入っていた)
# 承認ゲート(版22)で approvals 表(仕様 §6)と tool_calls.approval_id でつないだ
_V18 = """
CREATE TABLE IF NOT EXISTS tool_calls (
  id TEXT PRIMARY KEY,
  session_id TEXT,
  message_id TEXT,
  tool_id TEXT NOT NULL,
  arguments TEXT NOT NULL DEFAULT '{}',
  result TEXT NOT NULL DEFAULT '{}',
  risk TEXT NOT NULL,
  status TEXT NOT NULL,
  error TEXT,
  tainted INTEGER NOT NULL DEFAULT 0,
  started_at TEXT NOT NULL,
  duration_ms INTEGER
);
CREATE INDEX IF NOT EXISTS idx_tool_calls_message ON tool_calls(message_id);
CREATE INDEX IF NOT EXISTS idx_tool_calls_session ON tool_calls(session_id, started_at)
"""

# 版19: 検索を会話に組み込む(ADR 0119 の PR2)
# - messages.sources: 検索の結果を使って答えた返答(assistant)の出典(JSON:
#   {"query", "tool_id", "sources": [{"n","title","url","domain","published"}]})。
#   記憶づくりは、この返答の中身を「マスターの事実」の材料にしない(memory/longterm/jobs.py)
# - turn_logs.search_ms: そのターンで検索(判定・検索語づくり・取得)にかかった時間。
#   検索しなければ NULL
_V19 = """
ALTER TABLE messages ADD COLUMN sources TEXT;
ALTER TABLE turn_logs ADD COLUMN search_ms INTEGER
"""

# 版20: 触れ合いの記録(アバターに触れる機能。ADR 0120 の PR4)
# - touch_log: アバターに触れた1回ずつ。day は利用者の PC の日付(YYYY-MM-DD)。
#   前の日の分は、次に触れた・話したときに1日1件の出来事(episodes)にまとめ、summarized=1 にする。
#   古い行(touch.log_keep_days より前)は消す。まとめた出来事は記憶として残るので困らない
_V20 = """
CREATE TABLE IF NOT EXISTS touch_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  character_id TEXT NOT NULL,
  at TEXT NOT NULL,
  day TEXT NOT NULL,
  part TEXT NOT NULL,
  gesture TEXT NOT NULL,
  strokes INTEGER NOT NULL DEFAULT 0,
  stage TEXT NOT NULL DEFAULT 'normal',
  summarized INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_touch_log_day ON touch_log(character_id, day)
"""

# 版21: 返事の時間を段階ごとに残す(「返事が遅い」の原因を計測する)
# - turn_logs.timings: そのターンの段階ごとの時間(JSON。sentinel_core/turn_timing.py の TurnTimer)。
#   {"marks": {段階: 開始から何 ms 後}, "spans": {段階: 何 ms かかった},
#    "loaded": モデルが読み込み済みか, "gpu_percent": GPU に載っている割合, ...}。
#   声の時間は読み上げが終わってから書き足す
_V21 = """
ALTER TABLE turn_logs ADD COLUMN timings TEXT
"""

# 版22: 承認ゲート(ADR 0123。仕様 §6 の approvals)
# - approvals: 承認1件の結末。決まったときに1行だけ足し、あとから書き換えない(追記だけの監査記録)。
#   decision: approved / approved_session / declined / timeout / superseded
#   (tools/approval.py の Decision)
#   via: button(画面のボタン)/ text(チャットの「はい」)/ system(時間切れ・取りやめ)
#   args_hash: 許可した引数のハッシュ。tool_calls.arguments と突き合わせられる
#   summary: カードに出した「何をするか」の文
# - tool_calls.approval_id: その実行が、どの承認を経たか(承認の要らない実行は NULL)
_V22 = """
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY,
  session_id TEXT,
  message_id TEXT,
  tool_id TEXT NOT NULL,
  risk TEXT NOT NULL,
  args_hash TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  tainted INTEGER NOT NULL DEFAULT 0,
  requested_at TEXT NOT NULL,
  decided_at TEXT NOT NULL,
  decision TEXT NOT NULL,
  via TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_approvals_requested ON approvals(requested_at);
ALTER TABLE tool_calls ADD COLUMN approval_id TEXT
"""

# 版23: 声かけの記録(ADR 0124。エヴァから話しかける機能)
# - proactive_logs: 声かけ1回 = 1行。trigger はきっかけ(day_start / welcome_back など)、
#   key は同じ声かけを二度しないための名前(day_start:2026-12-13 など)、
#   source は言葉の出どころ(fixed = 決まったセリフ / llm = LLM の言葉づくり)、
#   reaction はマスターの反応(pending / replied / ignored / snoozed。proactive/log.py)
_V23 = """
CREATE TABLE IF NOT EXISTS proactive_logs (
  id TEXT PRIMARY KEY,
  character_id TEXT,
  trigger TEXT NOT NULL,
  key TEXT NOT NULL,
  line TEXT NOT NULL,
  source TEXT NOT NULL,
  session_id TEXT,
  message_id TEXT,
  created_at TEXT NOT NULL,
  reaction TEXT NOT NULL DEFAULT 'pending',
  reacted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_proactive_logs_char ON proactive_logs(character_id, created_at)
"""

# 版24: リマインダー(ADR 0124 PR5。「明日7時に起こして」)。タイマーと違い、コアを閉じても残る
# - status: pending(待っている)/ done(知らせた)/ cancelled(取り消した)
_V24 = """
CREATE TABLE IF NOT EXISTS reminders (
  id TEXT PRIMARY KEY,
  character_id TEXT,
  due_at TEXT NOT NULL,
  label TEXT NOT NULL DEFAULT '',
  session_id TEXT,
  created_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(status, due_at)
"""

# 版25: 夜の振り返り(ADR 0129)。どれも振り返り係(sentinel_core/reflection/)だけが書く
# - reflection_runs: 振り返り1回 = 1行(自己観測ログの始まり。E.V.A. 補足資料 §5 の A)。
#   day はその夜の「日」(朝5時で区切る。YYYY-MM-DD)、trigger は night / catchup / manual、
#   status は running / paused(話しかけられて止めた)/ done / failed。
#   covered_from〜covered_to は読み返した発言の範囲(次の回はこの続きから読む)。
#   steps は手順ごとの結果 {手順: done / skipped / failed}、stats は数字(JSON)。
#   elapsed_ms は止めたり続けたりした分も足した、かかった時間の合計
# - reflection_notes: 自分への申し送り(翌日の返事に入れる短い注意書き)。kind はぶれの項目、
#   before/after は小テストの前後の点。status は active / expired / removed(マスターが消した)/
#   rejected(試したが良くならなかった)
# - reflection_proposals: 人格の文の手直し提案。書き換えはしない(マスターが決める)。
#   status は pending / accepted / rejected / held
# - lora_candidates: 学習データの候補。kind は good(よい返事)/ rewrite(書き直した返事)。
#   messages は学習の形の会話(JSON)、rejected は書き直す前の返事(悪い例)。
#   status は pending / accepted / rejected / exported(書き出し済み)
_V25 = """
CREATE TABLE IF NOT EXISTS reflection_runs (
  id TEXT PRIMARY KEY,
  character_id TEXT,
  day TEXT NOT NULL,
  trigger TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'running',
  covered_from TEXT,
  covered_to TEXT NOT NULL,
  steps TEXT NOT NULL DEFAULT '{}',
  stats TEXT NOT NULL DEFAULT '{}',
  elapsed_ms INTEGER NOT NULL DEFAULT 0,
  started_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  finished_at TEXT,
  error TEXT
);
CREATE INDEX IF NOT EXISTS idx_reflection_runs_day ON reflection_runs(character_id, day);
CREATE TABLE IF NOT EXISTS reflection_notes (
  id TEXT PRIMARY KEY,
  character_id TEXT,
  kind TEXT NOT NULL,
  text TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  run_id TEXT,
  before_score REAL,
  after_score REAL,
  status TEXT NOT NULL DEFAULT 'active',
  renewals INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reflection_notes_char ON reflection_notes(character_id, status);
CREATE TABLE IF NOT EXISTS reflection_proposals (
  id TEXT PRIMARY KEY,
  character_id TEXT,
  kind TEXT NOT NULL,
  text TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  run_ids TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'pending',
  created_at TEXT NOT NULL,
  decided_at TEXT
);
CREATE TABLE IF NOT EXISTS lora_candidates (
  id TEXT PRIMARY KEY,
  character_id TEXT,
  run_id TEXT,
  kind TEXT NOT NULL,
  messages TEXT NOT NULL,
  rejected TEXT,
  situation TEXT NOT NULL DEFAULT '',
  emotion TEXT NOT NULL DEFAULT '',
  persona_hash TEXT,
  model TEXT,
  message_id TEXT,
  score REAL,
  reason TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',
  edited INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  decided_at TEXT,
  exported_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_lora_candidates_status ON lora_candidates(status, created_at)
"""

# 版26: 手持ちのメモを「知識」として読み込む(記憶まわりの調整 設計書 v0.1 の段4)。
# マスターについての記憶(facts / episodes)とは混ぜないので、表も索引も別にする。
# - knowledge_docs: 読み込んだファイル1つにつき1行。path は選んだフォルダ(root)からの相対の場所。
#   hash が同じなら読み直さない。error は読めなかった理由
# - knowledge_chunks: 見出しごとに分けた塊。model は埋め込みを作ったモデル(NULL ならまだ無い)。
#   返事に渡した塊は recall_traces に item_type = knowledge で残る
# - knowledge_fts: 言葉で探す索引(memory_fts と同じ trigram)。題名と見出しも入れる
_V26 = """
CREATE TABLE IF NOT EXISTS knowledge_docs (
  id TEXT PRIMARY KEY,
  root TEXT NOT NULL,
  path TEXT NOT NULL,
  title TEXT NOT NULL,
  hash TEXT NOT NULL,
  size INTEGER NOT NULL,
  mtime REAL NOT NULL,
  read_at TEXT NOT NULL,
  error TEXT,
  UNIQUE (root, path)
);
CREATE TABLE IF NOT EXISTS knowledge_chunks (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  heading TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL,
  embedding BLOB,
  model TEXT,
  dim INTEGER
);
CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_doc ON knowledge_chunks(doc_id, seq);
CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
  chunk_id UNINDEXED, text, tokenize='trigram'
)
"""

# 版27: 完全に削除した会話の原文の ID(ADR 0131。バックアップ)。文は残さず、ID だけを控える。
# 古いバックアップに戻したとき、消したはずの原文が生き返って、そこから記憶が作り直されるのを防ぐ
# (mem_deletions は記憶の ID だけなので、記憶になる前の原文を見分けられない)
_V27 = """
CREATE TABLE IF NOT EXISTS mem_purged_messages (
  message_id TEXT PRIMARY KEY,
  deleted_at TEXT NOT NULL
)
"""

MIGRATIONS: list[str] = [
    _V1,
    _V2,
    _V3,
    _V4,
    _V5,
    _V6,
    _V7,
    _V8,
    _V9,
    _V10,
    _V11,
    _V12,
    _V13,
    _V14,
    _V15,
    _V16,
    _V17,
    _V18,
    _V19,
    _V20,
    _V21,
    _V22,
    _V23,
    _V24,
    _V25,
    _V26,
    _V27,
]
SCHEMA_VERSION = len(MIGRATIONS)


def split_statements(script: str) -> list[str]:
    """移行 SQL を1文ずつに分ける。"""
    # 移行SQLは単純なDDLだけを書く(トリガー等の ; を含む文は使わない)前提で分割する
    return [stmt.strip() for stmt in script.split(";") if stmt.strip()]
