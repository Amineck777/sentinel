"""文を「意味の数字の並び(ベクトル)」に変える(ADR 0116 論点3: 意味の検索)。

キーワード検索は「同じ文字が入っているか」しか見ない。「晩ごはん」で「夕食は軽めにしている」を
見つけるには、意味が近いかを比べる必要がある。そのために、文を埋め込みモデルで
数百個の数字の並び(埋め込み・embedding)に変え、並びどうしの向きの近さ(コサイン距離)を測る。

使うのは Ollama の埋め込み API(/api/embed)と embeddinggemma(約 300M・多言語)。
- CPU で動かす(options.num_gpu=0)。8GB の VRAM はチャットのモデル(eva)でほぼ埋まっていて、
  2つ目のモデルを GPU に載せると eva が追い出されて、次の返答が遅くなるため
- 失敗しても(未インストール・タイムアウト)会話は止めない。呼び出し側がキーワード検索だけで続ける
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

import httpx

# モデルごとの決まった前置き(探す側 = 会話の一言, 探される側 = 記憶の文)。どれもモデルの説明書きの
# 推奨どおり。合わない前置きを付けると精度が落ちるので、ここに無いモデル(bge-m3 など、前置きが
# 要らないもの)には何も付けない。名前の前の方が一致すれば使う(「:0.6b」などのタグは問わない)
PREFIXES: dict[str, tuple[str, str]] = {
    "embeddinggemma": ("task: search result | query: ", "title: none | text: "),
    # Qwen3 の指示文は、日本語で使うときも英語で書くよう勧められている。記憶の側には付けない
    "qwen3-embedding": (
        "Instruct: Given a remark in a conversation, retrieve memories about the user "
        "that are relevant to it\nQuery:",
        "",
    ),
}


def prefixes(model: str) -> tuple[str, str]:
    """モデル名から (探す側の前置き, 探される側の前置き)。"""
    return next((p for name, p in PREFIXES.items() if model.startswith(name)), ("", ""))


class EmbedError(RuntimeError):
    """埋め込みを作れなかった(モデルが無い・推論サーバーが止まっている・時間切れ)。"""


class Embedder(Protocol):
    """埋め込みを作るもの。テストでは偽物に差し替える。"""

    @property
    def model(self) -> str: ...

    async def embed(
        self, texts: Sequence[str], *, query: bool = False, timeout: float | None = None
    ) -> list[list[float]]: ...


def ollama_base(llm_endpoint: str) -> str:
    """チャットの接続先(OpenAI 互換の .../v1)から、Ollama 本来の API の根元を出す。"""
    base = llm_endpoint.rstrip("/")
    return base[: -len("/v1")] if base.endswith("/v1") else base


class OllamaEmbedder:
    def __init__(
        self,
        endpoint: str,
        model: str,
        *,
        timeout_sec: float = 3,
        keep_alive: str = "1h",
        cpu_only: bool = True,
    ) -> None:
        self._url = endpoint.rstrip("/") + "/api/embed"
        self._model = model
        self._timeout = timeout_sec
        # 使い終わってもモデルを読み込んだままにしておく時間。毎回読み込み直すと数秒かかり、
        # 会話のたびの検索が時間切れになる(読み込み直しは CPU とメモリ約 0.6GB を使うだけ)
        self._keep_alive = keep_alive
        self._cpu_only = cpu_only
        self._client = httpx.AsyncClient()
        # 直前に探した言葉とその埋め込み。1ターンに同じ発言で手元の資料と記憶の両方を探すので、
        # 2回目は計算しない
        self._last_query: tuple[str, list[float]] | None = None

    @property
    def model(self) -> str:
        return self._model

    async def aclose(self) -> None:
        await self._client.aclose()

    async def embed(
        self, texts: Sequence[str], *, query: bool = False, timeout: float | None = None
    ) -> list[list[float]]:
        """文の並びを、同じ順の埋め込みの並びにする。query=True なら「探す側」の前置き。

        timeout は1回の呼び出しの上限(秒)。会話中の検索は短く、記憶の索引づくりは長めにする
        (索引づくりは最初にモデルを読み込むので、数秒かかることがある)。
        """
        if not texts:
            return []
        single = texts[0] if query and len(texts) == 1 else None
        if single is not None and self._last_query and self._last_query[0] == single:
            return [self._last_query[1]]
        prefix = prefixes(self._model)[0 if query else 1]
        payload: dict[str, object] = {
            "model": self._model,
            "input": [prefix + t for t in texts],
            "keep_alive": self._keep_alive,
        }
        if self._cpu_only:
            payload["options"] = {"num_gpu": 0}  # GPU の層を 0 にする = CPU だけで計算する
        try:
            r = await self._client.post(
                self._url, json=payload, timeout=timeout if timeout is not None else self._timeout
            )
            r.raise_for_status()
            vectors = r.json().get("embeddings")
        except httpx.HTTPStatusError as e:
            # 404 はたいてい「モデルが入っていない」(ollama pull embeddinggemma が必要)
            raise EmbedError(
                f"埋め込みを作れません(HTTP {e.response.status_code})。"
                f"`ollama pull {self._model}` を済ませたか確認してください"
            ) from e
        except (httpx.HTTPError, ValueError) as e:
            raise EmbedError(f"埋め込みを作れません: {type(e).__name__}: {e}") from e
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise EmbedError("埋め込みの応答の形が想定と違います")
        out = [[float(x) for x in v] for v in vectors]
        if single is not None:
            self._last_query = (single, out[0])
        return out
