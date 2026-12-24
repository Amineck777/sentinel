"""手持ちのメモを「知識」として読み込む(記憶まわりの調整 設計書 v0.1 の段4)。

マスターが選んだフォルダの .md / .txt を読むだけで取り込み、返事の前に関係のある所を探して
「手元の資料」として渡す。元のフォルダには一切書き込まない。
マスターについての記憶(memory/)とは表も検索も枠も別で、記憶づくりにも整理係にも渡さない。
"""

from sentinel_core.knowledge.lookup import Lookup
from sentinel_core.knowledge.service import KnowledgeConfig, KnowledgeService
from sentinel_core.knowledge.settings import KnowledgeSettings

__all__ = ["KnowledgeConfig", "KnowledgeService", "KnowledgeSettings", "Lookup"]
