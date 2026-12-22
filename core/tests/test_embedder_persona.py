"""埋め込み(memory/embedder.py)と口調の合成(character/persona.py)の単体テスト。

設計の健康診断 2026-11-30 の L3。どちらも他のテストから間接的には動いていたが、
失敗のしかた(Ollama が無い・モデルが無い・壊れた行)を直接は確かめていなかった。
埋め込みは本物の Ollama を使わず、httpx.MockTransport の偽サーバーで確かめる。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from sentinel_core.character.persona import FEWSHOT_LIMIT, compose_system_fragment
from sentinel_core.memory.embedder import (
    EmbedError,
    OllamaEmbedder,
    ollama_base,
    prefixes,
)

# --- 埋め込み ---

# embeddinggemma の前置き(探す側, 探される側)
QUERY, DOCUMENT = "task: search result | query: ", "title: none | text: "


def _embedder(handler, **kwargs) -> OllamaEmbedder:
    e = OllamaEmbedder("http://ollama:11434/", "embeddinggemma", **kwargs)
    e._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return e


def _run(e: OllamaEmbedder, texts: list[str], **kwargs) -> list[list[float]]:
    async def go() -> list[list[float]]:
        try:
            return await e.embed(texts, **kwargs)
        finally:
            await e.aclose()

    return asyncio.run(go())


def test_ollama_base_strips_openai_v1():
    assert ollama_base("http://127.0.0.1:11434/v1") == "http://127.0.0.1:11434"
    assert ollama_base("http://127.0.0.1:11434/v1/") == "http://127.0.0.1:11434"
    assert ollama_base("http://127.0.0.1:11434") == "http://127.0.0.1:11434"


def test_embed_sends_prefix_cpu_only_and_keep_alive():
    seen: list[dict[str, object]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/embed"
        body = json.loads(req.content)
        seen.append(body)
        return httpx.Response(200, json={"embeddings": [[1, 2.5]] * len(body["input"])})

    vecs = _run(_embedder(handler, keep_alive="30m"), ["夕食は軽め", "猫"])
    assert vecs == [[1.0, 2.5], [1.0, 2.5]]
    assert all(isinstance(x, float) for v in vecs for x in v)  # 整数で来ても float にそろえる
    body = seen[0]
    assert body["model"] == "embeddinggemma"
    assert body["input"] == [DOCUMENT + "夕食は軽め", DOCUMENT + "猫"]
    assert body["keep_alive"] == "30m"
    assert body["options"] == {"num_gpu": 0}  # CPU だけで動かす(eva を GPU から追い出さない)


def test_query_uses_query_prefix_and_gpu_can_be_allowed():
    seen: list[dict[str, object]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"embeddings": [[0.1]]})

    _run(_embedder(handler, cpu_only=False), ["晩ごはん"], query=True)
    assert seen[0]["input"] == [QUERY + "晩ごはん"]
    assert "options" not in seen[0]


def test_empty_input_does_not_call_server():
    def handler(req: httpx.Request) -> httpx.Response:  # pragma: no cover - 呼ばれたら失敗
        raise AssertionError("空のときは呼ばない")

    assert _run(_embedder(handler), []) == []


def test_missing_model_is_explained():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model not found"})

    with pytest.raises(EmbedError, match="ollama pull embeddinggemma"):
        _run(_embedder(handler), ["a"])


def test_prefix_depends_on_model():
    """前置きはモデルごと。知らないモデルに embeddinggemma の前置きを付けない。"""
    assert prefixes("embeddinggemma:latest") == (QUERY, DOCUMENT)
    query, document = prefixes("qwen3-embedding:0.6b")
    assert query.startswith("Instruct: ") and query.endswith("\nQuery:") and document == ""
    assert prefixes("bge-m3") == ("", "")


def test_connection_error_and_bad_shape_become_embed_error():
    def refuse(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(EmbedError, match="ConnectError"):
        _run(_embedder(refuse), ["a"])

    def wrong_count(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"embeddings": [[1.0]]})  # 2つ頼んで1つしか来ない

    with pytest.raises(EmbedError, match="形が想定と違います"):
        _run(_embedder(wrong_count), ["a", "b"])

    def not_json(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>")

    with pytest.raises(EmbedError, match="作れません"):
        _run(_embedder(not_json), ["a"])


def test_timeout_argument_overrides_default():
    seen: list[object] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.extensions["timeout"])
        return httpx.Response(200, json={"embeddings": [[0.0]]})

    _run(_embedder(handler, timeout_sec=3), ["a"])
    _run(_embedder(handler, timeout_sec=3), ["a"], timeout=20)
    assert seen[0]["read"] == 3
    assert seen[1]["read"] == 20


# --- 口調の合成 ---


def _pack(tmp_path: Path) -> Path:
    (tmp_path / "persona").mkdir()
    return tmp_path


def test_fragment_joins_persona_style_examples_and_business_rule(tmp_path: Path):
    root = _pack(tmp_path)
    (root / "persona" / "persona.md").write_text("落ち着いたメイド。", encoding="utf-8")
    (root / "persona" / "speech_style.md").write_text("丁寧語。", encoding="utf-8")
    (root / "persona" / "examples.jsonl").write_text(
        json.dumps({"situation": "朝", "reply": "おはようございます。"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    text = compose_system_fragment(root)
    sections = text.split("\n\n")
    assert sections[0] == "# キャラクター人格\n落ち着いたメイド。"
    assert sections[1] == "# 口調ルール\n丁寧語。"
    assert sections[2] == "# 話し方の参照例(この口調を維持する)\n[朝] おはようございます。"
    assert sections[3].startswith("# 業務整合(必須)")


def test_missing_files_leave_only_business_rule(tmp_path: Path):
    text = compose_system_fragment(_pack(tmp_path))
    assert text.startswith("# 業務整合(必須)")


def test_examples_skip_blank_and_broken_lines_and_stop_at_limit(tmp_path: Path):
    root = _pack(tmp_path)
    rows = ["", "{壊れた行", json.dumps({"reply": "状況なし"}, ensure_ascii=False)]
    rows += [json.dumps({"situation": f"s{i}", "reply": f"r{i}"}) for i in range(20)]
    (root / "persona" / "examples.jsonl").write_text("\n".join(rows), encoding="utf-8")
    text = compose_system_fragment(root)
    block = next(s for s in text.split("\n\n") if s.startswith("# 話し方の参照例"))
    lines = block.splitlines()[1:]
    assert len(lines) == FEWSHOT_LIMIT
    assert lines[0] == "[] 状況なし"  # 状況が無い例も使う
    assert lines[1] == "[s0] r0"


def test_examples_with_only_broken_lines_add_no_section(tmp_path: Path):
    root = _pack(tmp_path)
    (root / "persona" / "examples.jsonl").write_text("{x\n\n", encoding="utf-8")
    assert "# 話し方の参照例" not in compose_system_fragment(root)
