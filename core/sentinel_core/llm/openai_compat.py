"""OpenAI互換エンドポイント(Ollama等)へのストリーミングクライアント。

設計判断: 推論サーバー未起動でもコアとUIの開発を止めないため、接続失敗時は
案内文(オフライン応答)を LLMUnavailableError で返す(実装方針 §4)。配布版でも
「Ollamaが落ちている」状態をユーザーに文章で伝えられる。案内文はモデルの発言では
ないので、ChatService が履歴に保存せず通知として表示する。
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx

from sentinel_core.llm.client import LLMUnavailableError, Message

log = logging.getLogger("sentinel.llm")

OFFLINE_NOTICE = (
    "(オフライン応答)推論サーバーに接続できませんでした。"
    "Ollama が起動しているか、設定の llm.endpoint を確認してください。"
    "接続後はこのメッセージの代わりにモデルの応答が返ります。"
)


class OpenAICompatClient:
    def __init__(
        self, endpoint: str, model: str, timeout_sec: int = 120, think: bool = False
    ) -> None:
        self._endpoint = endpoint  # 例: http://127.0.0.1:11434/v1
        self._model = model
        # think=False のとき、思考を切る指定(reasoning_effort="none")を送る。
        # Ollama は OpenAI 互換 API でこれを think=false として扱う。対応していない
        # サーバーが 400 を返したら、以後は送らない(_send_reasoning_off を倒す)
        self._send_reasoning_off = not think
        # 返答の最後にトークン数(usage)を返してもらう指定。自己観測ログ用(ADR 0116)。
        # 受け付けないサーバーでは、思考オフの指定と一緒に外してやり直す
        self._send_usage = True
        # 直前の stream_chat で受け取ったトークン数({"prompt_tokens", "completion_tokens"})。
        # サーバーが返さなければ None。生成はセッションごとに直列なので、呼んだ直後に読めばよい
        self.last_usage: dict[str, int] | None = None
        # 接続は使い回す(リクエスト毎のクライアント生成はハンドシェイクコストが無駄)
        self._client = httpx.AsyncClient(timeout=timeout_sec)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def stream_chat(
        self, messages: list[Message], *, model: str | None = None
    ) -> AsyncIterator[str]:
        use_model = model or self._model
        self.last_usage = None  # 前のターンの値を残さない
        try:
            try:
                async for delta in self._stream(messages, use_model):
                    yield delta
            except httpx.HTTPStatusError as e:
                # 思考オフや usage の指定を受け付けないサーバー(古い Ollama 等)。
                # どちらが原因かは分からないので両方外して1回だけやり直す。
                # 応答は raise_for_status で止まるので、まだ1文字も返していない
                if e.response.status_code != 400 or not (
                    self._send_reasoning_off or self._send_usage
                ):
                    raise
                self._send_reasoning_off = False
                self._send_usage = False
                async for delta in self._stream(messages, use_model):
                    yield delta
        except httpx.TransportError as e:  # 接続不可・切断・タイムアウト → オフライン応答
            raise LLMUnavailableError(OFFLINE_NOTICE) from e
        except httpx.HTTPStatusError as e:  # 接続はできたがエラー(モデル名違い等)
            raise LLMUnavailableError(
                f"(推論サーバーエラー: HTTP {e.response.status_code})"
                f"モデル名 '{use_model}' が存在するか確認してください"
                "(キャラの character.yaml の llm.model、または設定の llm.chat_model)。"
            ) from e

    async def _stream(self, messages: list[Message], model: str) -> AsyncIterator[str]:
        url = f"{self._endpoint}/chat/completions"
        payload: dict[str, Any] = {"model": model, "messages": messages, "stream": True}
        if self._send_reasoning_off:
            payload["reasoning_effort"] = "none"
        if self._send_usage:
            payload["stream_options"] = {"include_usage": True}
        async with self._client.stream("POST", url, json=payload) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[len("data:") :].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                # usage は最後のチャンク(choices が空)に来る
                usage = chunk.get("usage") if isinstance(chunk, dict) else None
                if isinstance(usage, dict):
                    self.last_usage = {
                        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                        "completion_tokens": int(usage.get("completion_tokens") or 0),
                    }
                try:
                    # 思考モデルの思考は delta.reasoning に来る。返答(content)だけを使う
                    delta = chunk["choices"][0]["delta"].get("content")
                except (KeyError, IndexError, TypeError):
                    continue
                if delta:
                    yield delta

    async def complete_json(self, messages: list[Message], *, model: str | None = None) -> str:
        """ストリームせずに1回で答えを受け取り、本文(JSON のはず)を返す。記憶づくり用。

        response_format=json_object で「JSON だけを返す」ように頼む(Ollama は対応している)。
        受け付けないサーバーが 400 を返したら、その指定を外して1回だけやり直す
        (外しても指示文で JSON を頼んでいるので、多くは読める形で返ってくる)。
        """
        use_model = model or self._model
        url = f"{self._endpoint}/chat/completions"
        payload: dict[str, Any] = {
            "model": use_model,
            "messages": messages,
            "stream": False,
            "response_format": {"type": "json_object"},
        }
        if self._send_reasoning_off:
            payload["reasoning_effort"] = "none"
        try:
            resp = await self._client.post(url, json=payload)
            if resp.status_code == 400:
                payload.pop("response_format", None)
                payload.pop("reasoning_effort", None)
                resp = await self._client.post(url, json=payload)
            resp.raise_for_status()
            return str(resp.json()["choices"][0]["message"]["content"] or "")
        except httpx.TransportError as e:
            raise LLMUnavailableError(OFFLINE_NOTICE) from e
        except httpx.HTTPStatusError as e:
            raise LLMUnavailableError(
                f"(推論サーバーエラー: HTTP {e.response.status_code})記憶づくりに失敗しました"
            ) from e
        except (KeyError, IndexError, TypeError, ValueError) as e:  # 応答の形が想定外
            raise LLMUnavailableError(f"推論サーバーの応答を読めませんでした: {e}") from e

    async def warm_up(self, messages: list[Message], *, model: str | None = None) -> str:
        """モデルを読み込ませ、人格の文まで先に読ませておく(起動画面の間の先読み)。

        1文字だけ書かせる(max_tokens=1)ので、返事はすぐ終わる。会話と同じ口
        (/chat/completions)・同じ指定で送るのが大事: num_ctx などが違うと、Ollama は会話のときに
        モデルを読み込み直してしまい、先読みが無駄になる。keep_alive も会話と同じく送らない。
        Ollama は直前に読んだ文の頭(人格の文)を覚えておくので、最初の返事でその分の計算が省ける。
        戻り値: "ok" / "unreachable"(つながらない)/ "failed"(エラーを返した)
        """
        url = f"{self._endpoint}/chat/completions"
        payload: dict[str, Any] = {
            "model": model or self._model,
            "messages": messages,
            "stream": False,
            "max_tokens": 1,
        }
        if self._send_reasoning_off:
            payload["reasoning_effort"] = "none"
        try:
            resp = await self._client.post(url, json=payload)
            if resp.status_code == 400 and "reasoning_effort" in payload:
                # 思考オフの指定を受け付けないサーバー。外して1回だけやり直す
                payload.pop("reasoning_effort")
                resp = await self._client.post(url, json=payload)
            resp.raise_for_status()
        except httpx.TransportError:
            return "unreachable"
        except httpx.HTTPStatusError as e:
            log.warning("先読みで推論サーバーがエラーを返しました: HTTP %s", e.response.status_code)
            return "failed"
        return "ok"

    async def model_status(self, model: str | None = None) -> dict[str, Any] | None:
        """今そのモデルが読み込まれているか・GPU にどれだけ載っているか(返事の遅さの計測用)。

        Ollama 本来の API(/api/ps = `ollama ps` と同じ中身)に聞く。OpenAI 互換の口では
        「読み込みにかかった時間」が返ってこないので、返事の前に読み込み済みかを見ておけば、
        LLM の待ち時間が長いターンが「読み込み直し」のせいかどうかを見分けられる。
        - loaded: 読み込み済みなら True。False なら、このターンはモデルの読み込みから始まる
        - gpu_percent: モデルのうち VRAM に載っている割合。100 未満なら一部が CPU で動き、遅くなる
        Ollama 以外のサーバー・時間切れなどで分からなければ None(会話は止めない)。
        """
        use_model = _with_tag(model or self._model)
        base = self._endpoint.rstrip("/")
        base = base[: -len("/v1")] if base.endswith("/v1") else base
        try:
            # 返事を待たせないよう、短い時間で諦める(手元の Ollama ならふつう数ミリ秒で返る)
            r = await self._client.get(f"{base}/api/ps", timeout=0.5)
            r.raise_for_status()
            models = r.json().get("models") or []
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        for m in models:
            if not isinstance(m, dict) or _with_tag(str(m.get("name") or "")) != use_model:
                continue
            size = int(m.get("size") or 0)
            vram = int(m.get("size_vram") or 0)
            return {
                "loaded": True,
                "gpu_percent": round(vram * 100 / size) if size else None,
                # 読み込まれている文脈の長さ(新しい Ollama だけが返す)。num_ctx の確認用
                "context_length": m.get("context_length"),
                # ほかに読み込まれているモデルの数(VRAM の取り合いの手がかり)
                "others_loaded": len(models) - 1,
            }
        return {"loaded": False, "gpu_percent": None, "others_loaded": len(models)}

    async def is_reachable(self) -> bool:
        try:
            r = await self._client.get(f"{self._endpoint}/models", timeout=3)
            return r.status_code < 500
        except httpx.HTTPError:
            return False


def _with_tag(name: str) -> str:
    """Ollama のモデル名をそろえる。タグを省いた "eva" は "eva:latest" と同じもの。"""
    return name if ":" in name else name + ":latest"
