"""記憶づくり: 会話の原文から「出来事」と「マスターの事実」を取り出す(ADR 0116 論点1・2)。

記憶のグラフ 段階3 から、会話に出てきた人物・組織・場所・概念・目標(もの)も同じ呼び出しで
取り出す(呼び出しの回数は増やさない)。

LLM に会話を読ませ、JSON で書き出させる。モデルはチャットと同じもの(例: eva)を使い、
記憶係としての system を付けて呼ぶ。別のモデルを読み込ませないのは、8GB の VRAM に
2つ目のモデルを載せる余裕がないため(Ollama はモデル名が違うと読み込み直すことがある)。

LLM の出力は崩れることがある(余計な前置き、``` の囲み、範囲外の数値、知らない分類)。
ここで受け取り方を寛容にし、使えない項目だけ捨てる。全体が読めなければ例外にして、
呼び出し側(scheduler.py)が「失敗」として記録し、次の機会にやり直す。
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

from sentinel_core.emotion import judge
from sentinel_core.llm.client import LLMClient
from sentinel_core.memory.graph import ENTITY_KINDS, name_keys, normalize_when
from sentinel_core.memory.longterm import (
    FACT_CATEGORIES,
    Correction,
    Extraction,
    NewEntity,
    NewEpisode,
    NewFact,
    PendingMessage,
)

# 記憶係への指示。人格は演じさせない(要約が口調に引きずられないように)
EXTRACTOR_SYSTEM = """あなたは会話の記録係です。キャラクターは演じません。
渡された会話を読み、長期記憶として残すものを JSON だけで書き出してください。前置きや説明は不要です。

出力の形:
{"episode": {"summary": "...", "importance": 0.5},
 "facts": [{"category": "preference", "content": "マスターは...", "kind": "fact",
            "confidence": 0.9, "importance": 0.6, "expires_at": null, "valid_from": null,
            "sources": [1], "about": ["Python"]}],
 "corrections": [{"id": "F1", "action": "replace", "new_content": "マスターは..."}],
 "entities": [{"name": "Python", "kind": "concept", "aliases": []}]}

episode(この会話で何があったか):
- summary は1〜3文。第三者の視点で「マスターは〜」「{assistant}は〜」と書く
- 「今日」「明日」などは、会話の日付から具体的な日付に直す
- importance は 0〜1。あいさつだけ・雑談だけなら 0.2 以下。大事な出来事や相談なら高く
- 残すほどの内容がまったく無ければ "episode": null
- このアプリ({assistant}自身)の動作確認・不具合・エラー・接続テストについてのやり取りは、
  episode にも facts にも入れない(不具合は別のログで管理している)。
  ただし、マスターの仕事としてのプログラミングやエラー対応の話は、ふつうに記憶してよい

facts(マスター本人について、後の会話で役立つこと):
- 対象は、マスターの好み・苦手、予定、約束、仕事・学業、健康、人間関係、プロフィール、習慣
- {assistant}自身のこと、一般的な知識、その場限りのこと(「今お茶を飲んでいる」など)は入れない
- 今の気分・疲れ・眠さ・空腹・体調など「その時だけの状態」は facts に入れない。episode に書く
  (×「マスターは現在、疲れを感じている」 ○ 何度も話題になるなら「マスターは残業が多い」)
- content は1文で、主語は「マスターは」
- category は次のどれか: profile / preference / plan / promise / work / health /
  relationship / habit / other
- kind は、マスターが自分で言ったなら "fact"、会話からの推測なら "inference"
- confidence(確かさ)と importance(大事さ)は 0〜1
- expires_at は、予定や約束で日付が分かれば "YYYY-MM-DD"、分からなければ null
- valid_from は、マスターが「いつから」を言ったときだけ書く。"YYYY"・"YYYY-MM"・"YYYY-MM-DD" の
  どれか(「2020年から」→ "2020"、「先月から」→ 今日の日付から計算した月)。言っていなければ null
- sources は根拠になった発言の番号の配列
- 冗談・仮定の話・ごっこ遊びは事実にしない
- 「すでに覚えていること」と同じ内容は書かない
- about は、その事実が述べている entities の name の配列(無ければ [])

corrections(「すでに覚えていること」が、この会話で変わったとき):
- 前は正しかったが、状況が変わった(勉強中 → 習得した、転職した、引っ越した、好みが変わった)
  → {"id": "F番号", "action": "change", "new_content": "新しい1文", "valid_from": null}
  (valid_from は、いつ変わったかが分かれば facts と同じ形で。分からなければ null)
- 間違いだった・言い直した → {"id": "F番号", "action": "replace", "new_content": "新しい1文"}
- マスターが「忘れて」と言った → {"id": "F番号", "action": "forget"}
- 無ければ []

entities(会話に出てきた、固有のもの):
- kind は次のどれか: person(マスター以外の人物)/ org(会社・学校・団体)/ place(場所)/
  concept(技術・分野・趣味・作品など)/
  goal(マスターの目標・計画。「AIエンジニアになる」のような短い句)
- マスター本人と{assistant}は入れない
- name は会話で使われた呼び方。aliases は同じものの別の呼び方(「田中さん」と「田中部長」など)
- 「すでに知っているもの」と同じものなら、その名前をそのまま name に使う
- 「仕事」「ご飯」「今日」のような、ありふれた言葉は入れない
- 8個まで。無ければ []
"""

# 1回の記憶づくりで受け付ける事実の数の上限(LLM が暴走して大量に書いたときの歯止め)
MAX_FACTS_PER_JOB = 12
# 同じく、もの(人物・概念など)の数の上限。指示では8個までと頼み、少し余裕を持たせる
MAX_ENTITIES_PER_JOB = 10
# ものの名前の長さの上限(長いものは名前ではなく文なので捨てる)
MAX_NAME_CHARS = 40


class ExtractionError(ValueError):
    """LLM の出力から記憶を読み取れなかった。"""


def build_messages(
    pending: Sequence[PendingMessage],
    known_facts: Sequence[dict[str, Any]],
    assistant_name: str,
    now: datetime | None = None,
    known_entities: Sequence[str] = (),
    with_affect: bool = False,
) -> tuple[list[dict[str, str]], dict[str, str]]:
    """記憶係に渡す messages と、「F番号 → 事実の本物の ID」の対応表を作る。

    事実の ID(32桁)をそのまま見せると LLM が書き写し間違えるので、短い番号に置き換える。
    known_entities(すでに知っている人物・概念などの名前)を見せ、同じものは同じ名前で
    書かせる(名寄せの手助け。呼び方が揺れると別の点になってしまうため)。
    """
    now = now or datetime.now().astimezone()
    fact_ids: dict[str, str] = {}
    known_lines: list[str] = []
    for i, fact in enumerate(known_facts, start=1):
        key = f"F{i}"
        fact_ids[key] = str(fact["id"])
        known_lines.append(f"{key}: {fact['content']}")

    convo_lines: list[str] = []
    for i, m in enumerate(pending, start=1):
        speaker = "マスター" if m.role == "user" else assistant_name
        convo_lines.append(f"[{i}] {_local_time(m.created_at)} {speaker}: {m.content}")

    user = (
        f"今日の日付: {now:%Y-%m-%d}({_WEEKDAYS[now.weekday()]})\n\n"
        "## すでに覚えていること\n"
        + ("\n".join(known_lines) if known_lines else "(まだ無し)")
        + "\n\n## すでに知っているもの\n"
        + ("、".join(known_entities) if known_entities else "(まだ無し)")
        + "\n\n## 会話\n"
        + "\n".join(convo_lines)
    )
    system = EXTRACTOR_SYSTEM
    if with_affect:
        # キャラがいるときだけ、気持ちと関係の判定を相乗りさせる(疑似感情 PR4、emotion/judge.py)
        system += judge.PROMPT
    system = system.replace("{assistant}", assistant_name)
    return [{"role": "system", "content": system}, {"role": "user", "content": user}], fact_ids


async def extract(
    llm: LLMClient,
    pending: Sequence[PendingMessage],
    known_facts: Sequence[dict[str, Any]],
    assistant_name: str,
    model: str | None,
    known_entities: Sequence[str] = (),
    with_affect: bool = False,
) -> Extraction:
    """LLM に記憶を取り出させる。読み取れなければ ExtractionError。

    with_affect なら、キャラの気持ちと関係の変化も同じ呼び出しで書かせる(Extraction.affect)。
    """
    messages, fact_ids = build_messages(
        pending, known_facts, assistant_name, known_entities=known_entities, with_affect=with_affect
    )
    # JSON だけを返させる指定が使えるクライアント(OpenAICompatClient)ならそれを使う。
    # 無ければ(テスト用のモックなど)ふつうのストリームを集めて読む
    complete_json = getattr(llm, "complete_json", None)
    if complete_json is not None:
        text = await complete_json(messages, model=model)
    else:
        text = "".join([d async for d in llm.stream_chat(messages, model=model)])
    result = parse(text, pending, fact_ids, assistant_name)
    if with_affect:
        # 気持ちの欄は壊れていても捨てるだけ(記憶づくりは続ける)
        result.affect = judge.parse(_load_json(text).get("affect"), known_entities)
    return result


def parse(
    text: str,
    pending: Sequence[PendingMessage],
    fact_ids: dict[str, str],
    assistant_name: str | None = None,
) -> Extraction:
    """LLM の出力(JSON のはず)を Extraction に直す。使えない項目は黙って捨てる。"""
    data = _load_json(text)
    episode = _episode(data.get("episode"), pending)
    facts = [f for f in (_fact(x, pending) for x in _list(data.get("facts"))) if f]
    corrections = [
        c for c in (_correction(x, fact_ids) for x in _list(data.get("corrections"))) if c
    ]
    # マスター本人と、話し相手のキャラ自身は「もの」にしない(指示でも禁じているが安全網)
    skip = {k for n in _SELF_NAMES + (assistant_name or "",) for k in name_keys(n, "person")}
    entities: list[NewEntity] = []
    for x in _list(data.get("entities")):
        ent = _entity(x, skip)
        if ent and not any(e.name == ent.name for e in entities):
            entities.append(ent)
    return Extraction(
        episode=episode,
        facts=facts[:MAX_FACTS_PER_JOB],
        corrections=corrections,
        entities=entities[:MAX_ENTITIES_PER_JOB],
    )


# --- ここから下は、崩れた出力を受け止めるための小さな関数 ---

_WEEKDAYS = "月火水木金土日"
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _local_time(created_at: str) -> str:
    """DB の UTC 時刻を、利用者の PC の時刻(コアが動いている PC = 利用者の PC)で短く表す。"""
    try:
        t = datetime.strptime(created_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return ""
    return t.astimezone().strftime("%m-%d %H:%M")


def _load_json(text: str) -> dict[str, Any]:
    # ```json ... ``` の囲みや前置きがあっても、最初の { から最後の } までを読む
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ExtractionError(f"JSON が見つかりません: {text[:80]!r}")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as e:
        raise ExtractionError(f"JSON として読めません: {e}") from e
    if not isinstance(data, dict):
        raise ExtractionError("JSON の一番外側がオブジェクトではありません")
    return data


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _ratio(value: Any, default: float) -> float:
    """0〜1 の数に丸める。数でなければ default。"""
    try:
        x = float(value)
    except (TypeError, ValueError):
        return default
    return min(1.0, max(0.0, x))


def _sources(value: Any, pending: Sequence[PendingMessage]) -> list[str]:
    """発言番号の配列を、発言の本物の ID に直す。範囲外の番号は捨てる。"""
    ids: list[str] = []
    for n in _list(value):
        if isinstance(n, int) and 1 <= n <= len(pending):
            mid = pending[n - 1].id
            if mid not in ids:
                ids.append(mid)
    return ids


def _episode(value: Any, pending: Sequence[PendingMessage]) -> NewEpisode | None:
    if not isinstance(value, dict):
        return None
    summary = str(value.get("summary") or "").strip()
    if not summary:
        return None
    return NewEpisode(
        summary=summary,
        importance=_ratio(value.get("importance"), 0.3),
        # 出来事の出典は、そのまとまりの発言すべて
        source_message_ids=[m.id for m in pending],
    )


# 「その時だけの状態」を見分ける手がかり。時を表す語と、状態を表す語の両方を含む事実は捨てる。
# 指示文でも禁じているが、小さなモデルは守らないことがある(実機で「マスターは現在、疲れを
# 感じている」が4件できた)ための安全網。片方だけ(「現在SEとして働いている」)なら残す
_NOW_WORDS = ("現在", "今日", "今は", "今、", "いま", "さっき", "今朝", "今夜", "今晩")
_STATE_WORDS = ("疲れ", "疲労", "眠", "空腹", "お腹", "気分", "だる", "しんど", "体調")


def is_momentary(content: str) -> bool:
    """その時だけの状態(長く覚える事実ではないもの)か。"""
    return any(w in content for w in _NOW_WORDS) and any(w in content for w in _STATE_WORDS)


def _fact(value: Any, pending: Sequence[PendingMessage]) -> NewFact | None:
    if not isinstance(value, dict):
        return None
    content = str(value.get("content") or "").strip()
    if not content or is_momentary(content):
        return None
    category = str(value.get("category") or "other")
    expires = value.get("expires_at")
    sources = _sources(value.get("sources"), pending)
    return NewFact(
        category=category if category in FACT_CATEGORIES else "other",
        content=content,
        kind="inference" if value.get("kind") == "inference" else "fact",
        confidence=_ratio(value.get("confidence"), 0.5),
        importance=_ratio(value.get("importance"), 0.5),
        expires_at=expires if isinstance(expires, str) and _DATE.match(expires) else None,
        valid_from=normalize_when(value.get("valid_from"), _today()),
        # 出典の番号が無ければ、そのまとまりのマスターの発言を出典にする(原文へ戻れるように)
        source_message_ids=sources or [m.id for m in pending if m.role == "user"],
        about=_names(value.get("about"), 5),
    )


# マスター本人の呼び方(ものとして取り出さない)
_SELF_NAMES = ("マスター", "ご主人様", "私", "あなた", "ユーザー")


def _names(value: Any, limit: int) -> list[str]:
    """名前の配列。文字列でないもの・空・長すぎるものは捨てる。"""
    out: list[str] = []
    for x in _list(value):
        name = x.strip() if isinstance(x, str) else ""
        if name and len(name) <= MAX_NAME_CHARS and name not in out:
            out.append(name)
    return out[:limit]


def _entity(value: Any, skip: set[str]) -> NewEntity | None:
    if not isinstance(value, dict):
        return None
    names = _names([value.get("name")], 1)
    kind = str(value.get("kind") or "")
    if not names or kind not in ENTITY_KINDS:
        return None
    name = names[0]
    if name_keys(name, "person") & skip:
        return None
    aliases = [a for a in _names(value.get("aliases"), 5) if a != name]
    return NewEntity(name=name, kind=kind, aliases=aliases)


def _correction(value: Any, fact_ids: dict[str, str]) -> Correction | None:
    if not isinstance(value, dict):
        return None
    real_id = fact_ids.get(str(value.get("id") or ""))
    action = value.get("action")
    if real_id is None or action not in ("replace", "change", "forget"):
        return None
    new_content = str(value.get("new_content") or "").strip() or None
    if action in ("replace", "change") and new_content is None:
        return None
    since = normalize_when(value.get("valid_from"), _today()) if action == "change" else None
    return Correction(
        fact_id=real_id, action=str(action), new_content=new_content, valid_from=since
    )


def _today() -> date:
    """利用者の PC の今日(「いつから」が未来になっていないかを見る)。"""
    return datetime.now().astimezone().date()
