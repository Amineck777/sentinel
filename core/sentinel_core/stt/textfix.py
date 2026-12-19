"""聞き取った文字を、チャットへ送る前に整える(ADR 0125 §7「聞き間違いへの備え」)。

やること(この順):
  1. 前後の空白を取る
  2. 言い直し辞書で置き換える(例: 「えば」→「エヴァ」。よく聞き間違える言葉を直す)
  3. 送らないものを捨てる(None を返す)
     - 空・記号だけ
     - 「えー」「あの」などのつなぎ言葉だけ
     - Whisper 系がよく出す決まった幻聴(「ご視聴ありがとうございました」など)だけ
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

# 中身の無い発話とみなす「つなぎ言葉」。これだけで終わる聞き取りは送らない。
# 「うん」「はい」は返事として意味があるので入れない
FILLERS: frozenset[str] = frozenset(
    {"えー", "えっと", "えーと", "あー", "あの", "あのー", "うーん", "んー", "ん"}
)

# 無音や雑音のとき Whisper 系が出しがちな決まり文句(動画の字幕で学習したため)。
# これだけの聞き取りは捨てる。config の stt.drop_phrases で足せる
DEFAULT_DROP_PHRASES: tuple[str, ...] = (
    "ご視聴ありがとうございました",
    "ご清聴ありがとうございました",
    "チャンネル登録よろしくお願いします",
    "最後までご視聴いただきありがとうございます",
)

# 比べるときに無視する記号(句読点・空白・感嘆符など)
# 長音「ー」は残す(「うーん」と「うん」は別の言葉なので)
_PUNCT = re.compile(r"[\s、。,.!?！？…・「」『』()（）〜~]+")


def _core(text: str) -> str:
    """記号と空白を除いた中身だけにする(捨てるかどうかの判定用)。

    「えーーー」のような伸ばしすぎは「えー」にそろえる。
    """
    return re.sub("ー+", "ー", _PUNCT.sub("", text))


def apply_replacements(text: str, replace: Mapping[str, str]) -> str:
    """言い直し辞書を当てる。長い言葉から先に置き換える(短い言葉が長い言葉を壊さないように)。"""
    for wrong in sorted(replace, key=len, reverse=True):
        if wrong:
            text = text.replace(wrong, replace[wrong])
    return text


def clean_transcript(
    text: str,
    replace: Mapping[str, str] | None = None,
    drop_phrases: Iterable[str] = (),
) -> str | None:
    """チャットへ送る文字にする。送らないなら None。"""
    text = text.strip()
    if replace:
        text = apply_replacements(text, replace)
    core = _core(text)
    if not core:
        return None
    # 「えー」「あのー」だけ
    if core in FILLERS:
        return None
    for phrase in (*DEFAULT_DROP_PHRASES, *drop_phrases):
        if phrase and core == _core(phrase):
            return None
    return text


def hotwords_from(replace: Mapping[str, str], extra: Iterable[str] = ()) -> list[str]:
    """エンジンに渡す「出てきやすい言葉」の一覧。辞書の直し先(正しい言葉)と追加分を重複なく。"""
    out: list[str] = []
    for w in (*replace.values(), *extra):
        w = w.strip()
        if w and w not in out:
            out.append(w)
    return out


# 声で話しかけたターンに、LLM へ添える決まり(ADR 0125 PR5)。
# 2026-12-18 の実機で「テストテスト聞こえますか」をエラーの話と受け取ったことがあり、
# 聞き違い(エヴァ→では、応答→お通 など)もまだ多い。変な文なら当てずに聞き返してもらう。
VOICE_SYSTEM_NOTE = (
    "## 声での会話\n"
    "マスターの最後の発言は、マイクで聞き取って文字にしたもの。"
    "聞き違いで言葉が少し変わっていることがある(似た音の別の言葉・抜けた語)。"
    "意味が通らないときや大事な言葉があやしいときは、決めつけずに短く聞き返す。"
    "「聞こえますか」「テスト」は声が届いているかの確認なので、聞こえていると短く答える。"
    "声で読み上げるので、返事は短く、記号や箇条書きを使わない。"
)
