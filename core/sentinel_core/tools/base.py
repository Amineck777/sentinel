"""ツールの宣言と実行結果の形(仕様 §3.3・§5 のツール層の土台。ADR 0119)。

ツールは「名前・説明・引数の形(JSON Schema)・危険度」を宣言する。この形は
OpenAI 互換のツール呼び出し・Pydantic AI のツール・MCP のツール一覧と同じなので、
今は「コアが呼ぶ」ツールを、あとで「モデルが呼ぶ」形に替えても書き直さずに済む。

承認が要るかどうかは LLM の外で、宣言(危険度)と「汚れの印」から機械的に決める
(仕様 §3.3: 外部の文の中の指示で承認の要件は緩まない)。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol


class Risk(StrEnum):
    """ツールの危険度(仕様 §3.3 の read / write / destructive / external_send)。"""

    READ = "read"  # 読むだけ(検索・ページ取得もここ。外へ問い合わせるが、何も変えない)
    WRITE = "write"  # ファイルや設定を書き換える
    DESTRUCTIVE = "destructive"  # 消す・上書きする(取り返しがつかない)
    EXTERNAL_SEND = "external_send"  # メールの送信など、外へ中身を送り出す


@dataclass(frozen=True)
class ToolSpec:
    """ツールの宣言。id は仕様 §5 の決まり `{namespace}.{verb}_{object}`(例: web.search_web)。"""

    id: str
    description: str
    # 引数の形(JSON Schema の object)。モデルに見せるときもこのまま渡す
    parameters: dict[str, Any]
    risk: Risk = Risk.READ
    # PC の外へ問い合わせるか(検索語やURLが外へ出る)。画面で「外へ出たもの」を見せる目印
    network: bool = False

    def as_openai_tool(self) -> dict[str, Any]:
        """OpenAI 互換の tools 欄の1件(モデルにツールを見せる段階で使う)。

        関数名に「.」を使えない実装があるので、「.」は「__」に置き換える。
        """
        return {
            "type": "function",
            "function": {
                "name": self.id.replace(".", "__"),
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass
class ToolContext:
    """1回のツール実行の周り(どのターンのためか・外部の文が入ったか)。"""

    session_id: str | None = None
    message_id: str | None = None  # きっかけになったマスターの発言
    # 汚れの印(taint)。このターンに外部の文(検索結果・ページ)が入ったら True にする。
    # 印のあるターンでは、書き込み・削除・外への送信を必ず承認制にする(needs_approval)
    tainted: bool = False


@dataclass
class ToolResult:
    """ツールの実行結果。

    - data: プログラムが使う結果(検索の当たり・ページの本文など)
    - summary: 記録(tool_calls.result)に残す短い要約。ページ本文の全文は残さない
    - external: 外部の文を含むか。含むなら呼んだ側のターンに汚れの印が付く
    """

    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    summary: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    external: bool = False


class Tool(Protocol):
    """ツール本体。spec を持ち、run で実行する(引数は spec.parameters の形)。"""

    @property
    def spec(self) -> ToolSpec: ...

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult: ...


def needs_approval(spec: ToolSpec, ctx: ToolContext) -> bool:
    """このツールを実行する前に、マスターの承認が要るか。LLM の判断は入れない。

    - 読むだけのツールは要らない
    - 消す・外へ送るツールはいつも要る
    - 書き込みは、外部の文が入ったターン(汚れの印あり)では要る。
      印の無いターンの書き込みをどうするかは、承認ゲートの段階で決める(今は要る側に倒す)
    """
    if spec.risk == Risk.READ:
        return False
    if spec.risk in (Risk.DESTRUCTIVE, Risk.EXTERNAL_SEND):
        return True
    return True  # WRITE: 承認ゲートの段階で、印の無いときの扱いを決め直す
