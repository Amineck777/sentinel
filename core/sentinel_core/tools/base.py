"""ツールの宣言と実行結果の形(仕様 §3.3・§5 のツール層の土台。ADR 0119)。

ツールは「名前・説明・引数の形(JSON Schema)・危険度」を宣言する。この形は
OpenAI 互換のツール呼び出し・Pydantic AI のツール・MCP のツール一覧と同じなので、
今は「コアが呼ぶ」ツールを、あとで「モデルが呼ぶ」形に替えても書き直さずに済む。

承認が要るかどうかは LLM の外で、宣言(危険度)と「汚れの印」から機械的に決める
(仕様 §3.3: 外部の文の中の指示で承認の要件は緩まない)。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable


class Risk(StrEnum):
    """ツールの危険度(仕様 §3.3 の read / write / destructive / external_send)。"""

    READ = "read"  # 読むだけ(検索・ページ取得もここ。外へ問い合わせるが、何も変えない)
    WRITE = "write"  # ファイルや設定を書き換える
    DESTRUCTIVE = "destructive"  # 消す・上書きする(取り返しがつかない)
    EXTERNAL_SEND = "external_send"  # メールの送信など、外へ中身を送り出す


class ApprovalLevel(StrEnum):
    """承認の段階(ADR 0123)。歯車の「道具」で道具ごとに選べる。

    - ALWAYS: 毎回聞く(書き込みの既定。2026-12-12 悠斗の決定)
    - SESSION: この会話の間は、1回許可したらもう聞かない
    - NEVER: 聞かない(登録したアプリを開く・タイマーなど、登録や中身が許可の代わりになるもの)
    """

    ALWAYS = "always"
    SESSION = "session"
    NEVER = "never"


# 危険度ごとの「これより下げられない」段階。消す・外へ送るは設定でも毎回聞く(ADR 0123)
_FLOOR: dict[Risk, ApprovalLevel] = {
    Risk.DESTRUCTIVE: ApprovalLevel.ALWAYS,
    Risk.EXTERNAL_SEND: ApprovalLevel.ALWAYS,
}
# 段階の強さ(大きいほど聞く)。床との比較に使う
_STRENGTH = {ApprovalLevel.NEVER: 0, ApprovalLevel.SESSION: 1, ApprovalLevel.ALWAYS: 2}


def effective_level(risk: Risk, level: ApprovalLevel) -> ApprovalLevel:
    """設定の段階を、危険度の床より下がらないように直す。"""
    floor = _FLOOR.get(risk)
    if floor is not None and _STRENGTH[level] < _STRENGTH[floor]:
        return floor
    return level


def allows_session_grant(risk: Risk) -> bool:
    """「この会話の間は聞かなくていい」を受け付けるか。書き込みだけ(消す・外へ送るは毎回)。"""
    return risk == Risk.WRITE


def allows_text_answer(risk: Risk) -> bool:
    """チャットの「はい」の文字で許可してよいか。書き込みだけで、消す・外へ送るはボタンだけ。

    (2026-12-12 悠斗の決定。言葉の取り違えで取り返しのつかないことが起きないように)
    """
    return risk == Risk.WRITE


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
    # 承認の段階の既定(歯車で変えていないとき)。危険度の床より下には効かない
    approval: ApprovalLevel = ApprovalLevel.ALWAYS
    # 承認カードとエヴァのセリフに入れる「何をするか」の文。引数の名前を {path} のように書く。
    # LLM には書かせない(説明と実際の動きがずれないように。ADR 0123)
    summary: str = ""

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
    # 承認のセリフをそのターンの声で読み上げる係(会話のターンが入れる)。
    # 無ければ承認の係が新しく読み上げを始める。ターンの途中で新しく始めると、
    # そのターンの返事の声が止まってしまうため(tts/service.py は新しいターンが古い声を捨てる)
    speak: Callable[[str], None] | None = None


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
    # 実行の結末(tool_calls.status と同じ: ok / error / blocked / declined / timeout / cancelled)。
    # ToolRegistry.run が入れる。道具自身は入れなくてよい。
    # missing は、中身を確定できず何もしなかったとき(記録には残さない)
    status: str = "ok"
    # 実際に使った引数(prepare で確定したあと)と、missing のときに聞き返す引数の名前。
    # どちらも ToolRegistry.run が入れる
    args: dict[str, Any] | None = None
    missing: list[str] = field(default_factory=list)


class Tool(Protocol):
    """ツール本体。spec を持ち、run で実行する(引数は spec.parameters の形)。"""

    @property
    def spec(self) -> ToolSpec: ...

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult: ...


class AskBack(Exception):
    """中身を確定できないので、マスターに聞き返してほしい(prepare が投げる)。

    missing は聞き返す引数の名前。勝手に決めて実行しないために使う。
    """

    def __init__(self, *missing: str) -> None:
        super().__init__("・".join(missing))
        self.missing = list(missing)


@runtime_checkable
class PreparedTool(Protocol):
    """承認の前に、引数の中身を確定させる道具(ADR 0133)。作りたい道具だけが持つ。

    「火曜」のような言葉のまま承認を聞くと、許可した日と実際の日がずれるかもしれない。
    先に「1月5日(火) 15:00」まで計算し、カードの文・許可のハッシュ・実行に同じ中身を使う。
    prepare は計算だけをする(外への書き込みはしない。まだ許可をもらっていないため)。
    """

    def prepare(self, args: dict[str, Any]) -> dict[str, Any]: ...


def needs_approval(
    spec: ToolSpec,
    ctx: ToolContext,
    level: ApprovalLevel | None = None,
    *,
    session_granted: bool = False,
) -> bool:
    """このツールを実行する前に、マスターの承認が要るか。LLM の判断は入れない(ADR 0123)。

    - level: 歯車で選んだ段階(None なら道具の既定 spec.approval)
    - session_granted: この会話で「この会話の間は聞かなくていい」と許可済みか

    決まり(上から順に見る):
    1. 読むだけの道具は要らない
    2. 外部の文が入ったターン(汚れの印あり)は、どの段階でも要る
       (ファイルやページの中の指示で、承認なしに書き換えが走らないように)
    3. 段階を危険度の床まで引き上げる(消す・外へ送るは ALWAYS)
    4. ALWAYS は、書き込みで会話中の許可があるときだけ要らない。SESSION は会話中の許可で要らない。
       NEVER は要らない
    """
    if spec.risk == Risk.READ:
        return False
    if ctx.tainted:
        return True
    eff = effective_level(spec.risk, level or spec.approval)
    if eff == ApprovalLevel.NEVER:
        return False
    # 会話中の許可は書き込みにだけ効く(消す・外へ送るは毎回聞く)
    return not (session_granted and allows_session_grant(spec.risk))


def render_summary(spec: ToolSpec, args: dict[str, Any]) -> str:
    """承認カードに出す「何をするか」の文を、道具の決まった文と引数から作る。

    引数の値は改行を消して 80 字で切る(長いパスや注入めいた文でカードが崩れないように)。
    決まった文が無い・名前が合わないときは「(道具 id)を実行する」にする。
    """

    def clean(value: Any) -> str:
        text = " ".join(str(value).split())
        return text if len(text) <= 80 else text[:79] + "…"

    if spec.summary:
        try:
            return spec.summary.format_map({k: clean(v) for k, v in args.items()})
        except (KeyError, IndexError, ValueError, AttributeError):
            pass
    return f"{spec.id} を実行する"
