"""テスト全体の共通設定。"""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from sentinel_core.api import app as app_mod
from sentinel_core.memory.embedder import EmbedError


class _NoEmbedder:
    """埋め込みを作れない(Ollama が無い)ふりをする。

    create_app は既定で本物の OllamaEmbedder を作る。開発機で Ollama が動いていると、
    テストが本物の埋め込みモデルを呼んでしまい、遅く・結果が揺れる。意味の検索を確かめる
    テストは、偽物の埋め込みを create_app(embedder=...) で明示的に渡す。
    """

    def __init__(self, *args: object, **kwargs: object) -> None:
        self.model = "none"

    async def embed(
        self, texts: Sequence[str], *, query: bool = False, timeout: float | None = None
    ) -> list[list[float]]:
        raise EmbedError("テストでは埋め込みを作らない")


@pytest.fixture(autouse=True)
def _no_real_embedder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app_mod, "OllamaEmbedder", _NoEmbedder)
