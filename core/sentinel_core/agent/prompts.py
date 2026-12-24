"""基本人格・ツール方針プロンプト(キャラ非依存の土台。仕様 §5.1 agent/prompts)。

キャラクター(Character Pack)の口調フラグメントはここで合成する。
依存方向は agent → character(agentは「口調コンテキストを受け取る」だけ。§5.2)。
"""

from __future__ import annotations

import hashlib

from sentinel_core.character.pack import CharacterPack

# プロンプトの組み立て方の版。組み立ての規則(順番・見出し・記憶の入れ方など)を
# 変えたら上げる。自己観測ログ(turn_logs)に残し、変更の前後で応答を比べられるようにする
# 2026-11-29.1: 長期記憶(固定枠・想起枠・使い方)を人格の文の後ろに足すようにした(ADR 0116 PR3)
# 2026-11-29.2: 関係を1段たどった先の記憶も入れるようにした(記憶のグラフ 段階4)
# 2026-11-29.3: しまった記憶(段階5)を固定枠から外し、検索では弱めるようにした
# 2026-11-30.2: 内面メモ(疑似感情の体の調子と気持ち)を人格の文と記憶の間に入れた(ADR 0118 PR2)
# 2026-11-30.3: 内面メモに「マスターとの間柄」(関係の段階に合う振る舞い)を足した(ADR 0118 PR4)
# 2026-12-01.1: ネット検索の結果の欄(合言葉つきの枠)を system の最後に足すようにした(ADR 0119)
# 2026-12-01.2: 検索に失敗したときの欄で「調べる機能がない」と言わせないようにした(実機の指摘)
# 2026-12-01.3: 検索結果の欄に「調べられたので、できないと言わない」「数字は資料のまま」を足した
# 2026-12-01.4: 検索結果の欄を system の最後から「最後のマスターの発言の前」へ移した
#               (実機で資料を無視したため)
# 2026-12-01.5: 資料ごとに「今日読んだページ / 検索サイトの抜粋」を付け、食い違えば前者を優先。
#               持ち越した資料には「今の話と関係が無ければ触れない」を足した
# 2026-12-01.6: 今日の触れ合いの1行(アバターに触れる機能)を内面メモと記憶の間に入れた(ADR 0120)
# 2026-12-12.1: 内面メモの「マスターとの間柄」で、初期段階でも意見は率直に言うようにした
#               (人格の更新「内面は自立」。冗談・個人的な話だけ段階で変える)
# 2026-12-21.1: 夜の振り返りの申し送り(最大3行)を人格の文のすぐ後ろに入れた(ADR 0129)
# 2026-12-24.1: 手元の資料(知識)の欄を、合うものがあるターンだけ最後の発言の前に付けた
PROMPT_VERSION = "2026-12-24.1"

BASE_SYSTEM_PROMPT = (
    "あなたはSENTINEL、ユーザーのPC上で動作するローカルアシスタントです。"
    "正確さを最優先し、わからないことは推測で断定しないでください。"
    "破壊的な操作は必ずユーザーの確認を取る方針で振る舞ってください。"
)


def system_prompt(character_fragment: str | None = None) -> str:
    """土台プロンプトにキャラクター口調フラグメント(任意)を合成する。"""
    if character_fragment:
        return BASE_SYSTEM_PROMPT + "\n\n" + character_fragment
    return BASE_SYSTEM_PROMPT


def build_system(pack: CharacterPack | None, fragment: str | None) -> str | None:
    """このターンで送る system の文。None なら system を送らない。

    - Pack が file モード: 人格の文(ファイル)をそのまま使う。人格の文が完結しているので、
      SENTINEL の土台プロンプトは足さない(足すと「あなたはSENTINEL」と人格がぶつかる)
    - Pack が model モード: 送らない(送ると Ollama が Modelfile の SYSTEM を捨てるため)
    - それ以外(pack モード・汎用モード): 土台プロンプト + 口調フラグメント
    思い出した記憶(ADR 0116)は、ChatService がこの文の後ろに足す(memory/recall.py)。
    """
    if pack and pack.system_text:
        return pack.system_text
    if pack and pack.use_model_system:
        return None
    return system_prompt(fragment)


def persona_hash(system: str | None) -> str | None:
    """人格の版の指紋(system の SHA-256 の先頭12桁)。system を送らないときは None。

    人格の文を書き換えると値が変わるので、観測ログで「いつ人格を変えたか」が分かる。
    """
    if system is None:
        return None
    return hashlib.sha256(system.encode("utf-8")).hexdigest()[:12]
