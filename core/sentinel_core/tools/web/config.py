"""検索の設定(画面の歯車 → 調べもの)。モードとエンジンは DB の kv、Tavily のキーは OS の保存先。

置き場所の決まり(MAINTENANCE.md の M5): 日常で変えるもの(モード・エンジン・キー)は画面、
調整する値(件数・文字数・秒数)は config.yaml の search:。画面で変えた値が config より優先。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from sentinel_core.secret_store import get_secret, set_secret

MODES = ("off", "on_request", "auto")
ENGINES = ("ddgs", "tavily")
MODE_KEY = "search.mode"
ENGINE_KEY = "search.engine"
TAVILY_SECRET = "tavily_api_key"


class KV(Protocol):
    """db/store.py の Store の kv の部分。"""

    def get_state(self, key: str) -> str | None: ...

    def set_state(self, key: str, value: str) -> None: ...


class SearchSettings:
    def __init__(
        self,
        kv: KV,
        defaults: dict[str, Any],
        *,
        get_key: Callable[[str], str | None] = get_secret,
        set_key: Callable[[str, str | None], None] = set_secret,
    ) -> None:
        self._kv = kv
        self._defaults = defaults  # config の search:(画面で変えていないときの値)
        self._get_key = get_key
        self._set_key = set_key

    def mode(self) -> str:
        value = self._kv.get_state(MODE_KEY) or str(self._defaults.get("mode") or "")
        return value if value in MODES else "on_request"

    def engine(self) -> str:
        value = self._kv.get_state(ENGINE_KEY) or str(self._defaults.get("engine") or "")
        return value if value in ENGINES else "ddgs"

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"mode は {' / '.join(MODES)} のどれか: {mode!r}")
        self._kv.set_state(MODE_KEY, mode)

    def set_engine(self, engine: str) -> None:
        if engine not in ENGINES:
            raise ValueError(f"engine は {' / '.join(ENGINES)} のどれか: {engine!r}")
        self._kv.set_state(ENGINE_KEY, engine)

    def tavily_key(self) -> str | None:
        return self._get_key(TAVILY_SECRET)

    def set_tavily_key(self, key: str | None) -> None:
        """キーを保存する(None・空なら消す)。保存先が使えなければ SecretStoreError。"""
        self._set_key(TAVILY_SECRET, (key or "").strip() or None)

    def provider_config(self) -> dict[str, Any]:
        """検索エンジンを作るための設定(config の search: に、画面のエンジンを重ねたもの)。"""
        return {**self._defaults, "engine": self.engine()}

    def status(self) -> dict[str, Any]:
        """画面に返す今の設定。キーそのものは返さない(あるかどうかだけ)。"""
        engine = self.engine()
        has_key = self.tavily_key() is not None
        return {
            "mode": self.mode(),
            "engine": engine,
            "has_tavily_key": has_key,
            # Tavily を選んでいてもキーが無ければ ddgs で検索している
            "active_engine": "tavily" if engine == "tavily" and has_key else "ddgs",
        }
