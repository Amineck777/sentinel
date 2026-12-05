"""文ごとの仕草の選び方(gesture.py と、expression.py の仕草タグ。ADR 0121 PR4)。"""

from __future__ import annotations

from pathlib import Path

import pytest

from sentinel_core.character.pack import load_pack
from sentinel_core.expression import GestureTag, Line, Tag, TagFilter, TurnExpression
from sentinel_core.gesture import GESTURE_TAG_NOTE, GESTURES, GestureGuesser, guesser_from


def guess(sentence: str) -> str | None:
    g = GestureGuesser().guess(sentence)
    return g.gesture if g else None


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("おかえりなさいませ、マスター。", "bow"),
        ("申し訳ございません。", "bow"),
        ("はい、かしこまりました。", "bow"),  # 「はい」より「かしこまりました」を先に見る
        ("はい、そうします。", "nod"),
        ("そうですね、それがよろしいかと。", "nod"),
        ("そうですね…少し考えさせてください。", "think"),
        ("少々お待ちくださいませ。", "think"),
        ("明日は晴れるでしょうか。", "tilt"),
        ("もうお休みになりますか？", "tilt"),
        ("お任せください。", "hand_chest"),
        ("ふふ、マスターったら。", "hand_mouth"),
        ("「こちらが資料です」", "present"),  # 頭の括弧は飛ばして見る
        ("いってらっしゃいませ。", "wave"),
        ("今日は雨です。", None),
    ],
)
def test_guess_from_words(sentence: str, expected: str | None):
    assert guess(sentence) == expected


def test_head_only_cues_do_not_fire_mid_sentence():
    # 謝罪・挨拶は文の頭だけ。途中の「申し訳」ではお辞儀しない
    assert guess("それは申し訳ないことをしました。") is None
    # 「そうですか。」は相づち。？の付いた問いかけだけ首をかしげる
    assert guess("そうですか。") is None


def test_guess_reports_cue():
    g = GestureGuesser().guess("こちらです。")
    assert g is not None and (g.gesture, g.cue) == ("present", "^こちら")


def test_tag_filter_separates_emotion_and_gesture_tags():
    f = TagFilter()
    items = f.feed("[joy][b") + f.feed("ow] おかえりなさいませ。[hand_mouth]ふふ")
    assert [type(i) for i in items] == [Tag, GestureTag, str, GestureTag, str]
    assert [str(i) for i in items] == ["joy", "bow", "おかえりなさいませ。", "hand_mouth", "ふふ"]


def test_gesture_tag_applies_to_one_sentence_only():
    t = TurnExpression(GestureGuesser())
    lines = []
    for d in ["[present]", "これです。", "次は雨です。", "[wave]", "では"]:
        lines += t.feed(d)[1]
    lines += t.flush()[1]
    assert [(ln.text, ln.gesture, ln.source) for ln in lines] == [
        ("これです。", "present", "tag"),
        ("次は雨です。", None, None),  # 表情と違って次の文へは持ち越さない
        ("では", "wave", "tag"),
    ]


def one(t: TurnExpression, text: str) -> Line:
    """1 文だけ流して、その文の結果を返す(文は続きを待つので flush まで)。"""
    lines = t.feed(text)[1] + t.flush()[1]
    assert len(lines) == 1
    return lines[0]


def test_tag_wins_over_guess_and_no_guesser_means_tags_only():
    assert one(TurnExpression(GestureGuesser()), "[nod]おかえりなさいませ。")[2:4] == ("nod", "tag")
    # 推測係なし: 言葉からは選ばない
    assert one(TurnExpression(), "おかえりなさいませ。").gesture is None


def test_pack_motion_overrides_cues_and_limits_gestures():
    g = guesser_from({"gestures": ["bow", "wave"], "cues": {"wave": ["^またね"]}})
    assert g.guess("またね、マスター。").gesture == "wave"  # type: ignore[union-attr]
    assert g.guess("いってらっしゃいませ。") is None  # 標準の手がかりは置き換わった
    assert g.guess("はい、そうします。") is None  # nod は使わない
    # 使わない仕草はタグでも出さない
    assert one(TurnExpression(g), "[nod]はい。").gesture is None


@pytest.mark.parametrize(
    "motion",
    [
        {"gestures": ["dance"]},
        {"cues": {"jump": ["やった"]}},
        {"cues": {"bow": [1]}},
        {"gestures": "bow"},
    ],
)
def test_pack_motion_typos_are_errors(motion):
    with pytest.raises(ValueError):
        guesser_from(motion)


def test_invalid_motion_makes_pack_invalid(tmp_path: Path):
    (tmp_path / "character.yaml").write_text(
        "id: x\nmotion:\n  gestures: [dance]\n", encoding="utf-8"
    )
    pack = load_pack(tmp_path)
    assert not pack.valid and "dance" in (pack.error or "")


def test_tag_note_lists_every_gesture():
    assert all(f"[{g}]" in GESTURE_TAG_NOTE for g in GESTURES)
