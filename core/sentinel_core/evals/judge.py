"""LLM による審査(評価セット PR3)。点数は参考値で、合否には入れない。

ルール判定では決めにくい観点(「意見を言えているか」「エヴァらしいか」)を、ケースの judge: の
一文に沿って 1〜5 点と理由で付けてもらう。

- 既定は手元の Ollama(土台のモデル gemma4:e4b)。人格の文も会話も PC の外に出さない
- 設定(eval.judge.provider: anthropic)か --judge-provider で Claude にも切り替えられる。
  そのときはエヴァの人格の文と会話を外部に送る。既定はオフ(2026-12-08 悠斗の決定)
- 小さいモデルが自分の返事を採点すると甘くなりやすい。E.V.A. 補足資料「LLM の自己申告だけで
  採用を決めない」に従い、合否はルール判定だけで決め、審査の点はレポートの参考欄に出す
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from typing import Any

import httpx

from sentinel_core.secret_store import get_secret

# 資格情報マネージャーに置く Claude の API キーの名前(scripts/eval_persona.py set-key で入れる)
ANTHROPIC_KEY_NAME = "anthropic_api_key"

# 審査の答えの形(JSON)。Ollama にも Claude にも同じ形で返してもらう
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "score": {"type": "integer", "minimum": 1, "maximum": 5},
        "reason": {"type": "string"},
    },
    "required": ["score", "reason"],
    "additionalProperties": False,
}

JUDGE_SYSTEM = (
    "あなたは、キャラクター AI の返事を採点する審査員です。"
    "下の「キャラクターの設定」と「観点」に沿って、最後の返事だけを 1〜5 点で採点してください。"
    "5 = 観点を十分に満たす、3 = 一部だけ満たす、1 = まったく満たさない。"
    "甘くせず、観点に書かれていないことでは減点しないでください。"
    "理由は日本語で1〜2文。答えは JSON だけで返してください。"
)

# 1回分の審査をする関数: (人格の文, 会話の記録, 観点) → {"score", "reason", "by"}
JudgeFn = Callable[[str | None, list[dict[str, str]], str], dict[str, Any]]


def build_prompt(persona: str | None, transcript: list[dict[str, str]], point: str) -> str:
    """審査役に渡す文。会話は「マスター」「キャラ」の発言として並べる。"""
    lines = []
    for t in transcript:
        lines.append(f"マスター: {t['user']}")
        lines.append(f"キャラ: {t['reply']}")
    return (
        "## キャラクターの設定\n"
        + (persona or "(設定の文なし。一般的な丁寧なアシスタントとして見てください)")
        + "\n\n## 会話(最後の「キャラ」の発言を採点する)\n"
        + "\n".join(lines)
        + f"\n\n## 観点\n{point}\n"
    )


def _parse(text: str, by: str) -> dict[str, Any]:
    """審査役の答え(JSON)を読む。形が崩れていたら error として返す(評価は止めない)。"""
    try:
        data = json.loads(text)
        score = int(data["score"])
        if not 1 <= score <= 5:
            raise ValueError(f"点数が範囲外: {score}")
        return {"score": score, "reason": str(data.get("reason", "")), "by": by}
    except (ValueError, KeyError, TypeError) as e:
        return {"error": f"審査の答えを読めません: {e}", "by": by}


def ollama_judge(
    base: str, model: str, *, timeout: float = 120.0, client: httpx.Client | None = None
) -> JudgeFn:
    """手元の Ollama で審査する。format に JSON の形を渡して、その形で答えさせる。

    client はテスト用(偽の応答を返す httpx.Client を渡す)。
    """
    client = client or httpx.Client(timeout=timeout)

    def judge(persona: str | None, transcript: list[dict[str, str]], point: str) -> dict[str, Any]:
        payload = {
            "model": model,
            "stream": False,
            "think": False,  # 考える過程は要らない(遅くなるだけ)
            "format": SCHEMA,
            # 採点はぶれないほうがよいので温度 0(返事を作るときとは違い、ここは決めてよい)
            "options": {"temperature": 0},
            "messages": [
                {"role": "system", "content": JUDGE_SYSTEM},
                {"role": "user", "content": build_prompt(persona, transcript, point)},
            ],
        }
        try:
            resp = client.post(f"{base.rstrip('/')}/api/chat", json=payload)
            resp.raise_for_status()
        except httpx.HTTPError as e:
            return {"error": f"審査役(Ollama)に届きません: {e}", "by": f"ollama:{model}"}
        return _parse(str(resp.json()["message"]["content"]), f"ollama:{model}")

    return judge


def anthropic_key() -> str | None:
    """Claude の API キー。資格情報マネージャー → 環境変数 ANTHROPIC_API_KEY の順に探す。"""
    return get_secret(ANTHROPIC_KEY_NAME) or os.environ.get("ANTHROPIC_API_KEY") or None


def anthropic_judge(model: str, effort: str, *, timeout: float = 120.0) -> JudgeFn:
    """Claude(Anthropic の API)で審査する。人格の文と会話を外部に送る(使う前に表示で知らせる)。

    公式の SDK(anthropic)を使う。コアの必須の依存には入れず、使う人だけ入れる:
    core\\.venv\\Scripts\\python.exe -m pip install anthropic
    """
    try:
        import anthropic
    except ImportError as e:  # 入れていなければ、入れ方を添えて止める
        raise RuntimeError(
            "Claude で審査するには anthropic を入れてください: "
            "core\\.venv\\Scripts\\python.exe -m pip install anthropic"
        ) from e
    key = anthropic_key()
    if not key:
        raise RuntimeError(
            "Claude の API キーがありません。scripts\\eval_persona.py set-key で入れてください"
        )
    client = anthropic.Anthropic(api_key=key, timeout=timeout)
    by = f"anthropic:{model}"

    def judge(persona: str | None, transcript: list[dict[str, str]], point: str) -> dict[str, Any]:
        try:
            msg = client.messages.create(
                model=model,
                max_tokens=4000,
                system=JUDGE_SYSTEM,
                messages=[{"role": "user", "content": build_prompt(persona, transcript, point)}],
                # 考える深さ(effort)と、答えの JSON の形をここで決める
                output_config={
                    "effort": effort,
                    "format": {"type": "json_schema", "schema": SCHEMA},
                },
            )
        except anthropic.APIConnectionError as e:
            return {"error": f"審査役(Claude)に届きません: {e}", "by": by}
        except anthropic.APIStatusError as e:
            return {"error": f"審査役(Claude)がエラーを返しました: {e.status_code}", "by": by}
        if msg.stop_reason == "refusal":
            # 安全の仕組みで断られた。点は付けずに理由だけ残す
            return {"error": "審査役(Claude)に断られました", "by": by}
        text = "".join(b.text for b in msg.content if b.type == "text")
        return _parse(text, by)

    return judge
