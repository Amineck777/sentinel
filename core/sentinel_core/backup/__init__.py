"""エヴァの記憶のバックアップ(ADR 0131)。

- settings.py: 調整値(config.yaml の backup:)と、歯車で決める置き場所・自動・一緒に守るフォルダ
- archive.py : 1回分の ZIP を作る・読む・確かめる
- keep.py    : どの回を残すか(日ごと・週ごと・月ごと)
- restore.py : 戻す予約と、起動のとき DB を開く前の入れ替え
- disks.py   : 2つの場所が同じ1台のディスクかを Windows に聞く
- service.py : 上をつなぐ係(いつ取るか・今すぐ取る・一覧・古い分を消す)

外へは何も送らない。GPU も使わない。
"""

from sentinel_core.backup.archive import BackupError
from sentinel_core.backup.restore import apply_pending
from sentinel_core.backup.service import BackupService
from sentinel_core.backup.settings import BackupConfig

__all__ = ["BackupConfig", "BackupError", "BackupService", "apply_pending"]
