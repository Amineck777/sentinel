"""共通の小さな部品のテスト(設計の健康診断 2026-11-30 の L1)。

- llm/json_reply.json_object: LLM の返事から JSON を取り出す(記憶づくり・推定・整理・話題が使う)
- db/values: id の作り方(new_id)と、JSON の配列を入れた列の読み方(json_str_list)
- emotion/body.clamp: 値を範囲に収める(体・気持ち・脳波・関係性が使う)
"""

from __future__ import annotations

import pytest

from sentinel_core.db import json_str_list, new_id
from sentinel_core.emotion.body import clamp
from sentinel_core.llm.json_reply import json_object


class _MyError(Exception):
    pass


def test_json_object_reads_between_first_and_last_brace() -> None:
    assert json_object('```json\n{"a": 1}\n```', _MyError) == {"a": 1}
    assert json_object('答え: {"a": {"b": [1, 2]}} 以上', _MyError) == {"a": {"b": [1, 2]}}


def test_json_object_returns_any_value_shape_check_is_callers_job() -> None:
    # { と } に挟まれていれば読む。一番外側がオブジェクトかどうかは呼ぶ側が見る
    assert json_object('{"a": 1}', _MyError) == {"a": 1}


def test_json_object_raises_callers_error_with_same_messages() -> None:
    with pytest.raises(_MyError, match=r"^JSON が見つかりません: 'ごめんなさい'$"):
        json_object("ごめんなさい", _MyError)
    with pytest.raises(_MyError, match="JSON が見つかりません"):
        json_object("} 逆向き {", _MyError)
    with pytest.raises(_MyError, match="^JSON として読めません: ") as e:
        json_object("{a: 1}", _MyError)
    assert e.value.__cause__ is not None  # 元の JSONDecodeError をつないでいる


def test_json_object_message_shows_only_first_80_chars() -> None:
    with pytest.raises(_MyError) as e:
        json_object("x" * 200, _MyError)
    assert str(e.value) == f"JSON が見つかりません: {'x' * 80!r}"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ('["a", "b"]', ["a", "b"]),
        ("[1, null]", ["1", "None"]),
        (None, []),
        ("", []),
        ("{}", []),
        ("壊れた", []),
        (5, []),
    ],
)
def test_json_str_list(value: object, expected: list[str]) -> None:
    assert json_str_list(value) == expected


def test_new_id_is_32_hex_and_unique() -> None:
    ids = {new_id() for _ in range(100)}
    assert len(ids) == 100
    assert all(len(i) == 32 and int(i, 16) >= 0 for i in ids)


def test_clamp() -> None:
    assert clamp(1.5) == 1.0
    assert clamp(-0.2) == 0.0
    assert clamp(0.3) == 0.3
    assert clamp(-1.5, -1, 1) == -1
    assert clamp(0.1, -0.03, 0.03) == 0.03
