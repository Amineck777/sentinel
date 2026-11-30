"""互換のための読み込み直し。中身は sentinel_core/db/ へ移した(設計の健康診断 2026-11-30 の M4)。

新しいコードは `from sentinel_core.db import Store, now_iso` を使う。
ここは、手元のスクリプトや古いノートの例が
`sentinel_core.memory.store` を読んでも動くように残している。
"""

from sentinel_core.db import MIGRATIONS, SCHEMA_VERSION, SchemaTooNewError, Store, now_iso

__all__ = ["MIGRATIONS", "SCHEMA_VERSION", "SchemaTooNewError", "Store", "now_iso"]
