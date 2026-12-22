"""アプリ全体の DB(sentinel.db)の層(設計の健康診断 2026-11-30 の M4)。

- migrations.py: 表の定義と、版ごとの移行 SQL(MIGRATIONS)
- store.py: DB を開いて移行し、会話・観測ログ・状態(kv)を読み書きする Store
- values.py: id の作り方(new_id)と、JSON の配列を入れた列の読み方(json_str_list)

記憶(memory/)・感情(emotion/)・声(tts/)・会話(agent/)はこの層を使う。
この層は sentinel_core の他のパッケージに依存しない(token_budget のような部品は除く)。
"""

from sentinel_core.db.migrations import MIGRATIONS, SCHEMA_VERSION
from sentinel_core.db.store import SchemaTooNewError, Store, copy_db, now_iso
from sentinel_core.db.values import json_str_list, new_id

__all__ = [
    "MIGRATIONS",
    "SCHEMA_VERSION",
    "SchemaTooNewError",
    "Store",
    "copy_db",
    "json_str_list",
    "new_id",
    "now_iso",
]
