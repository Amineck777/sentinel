"""触れ合い(アバターに触れる機能。設計 v0.1・ADR 0120)のテスト。

- touch.yaml の読み込みと書き間違いの検出
- POST /v1/touch: 部位 × 押し方のセリフ、連打の段階、話し中は遮らない、汎用モード
- 疑似感情: 撫でで照れ・オキシトシン(1日の上限)、胸などは驚き+照れ(断らない)
"""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.character.pack import load_pack
from sentinel_core.settings import Settings
from sentinel_core.touch.lines import DEFAULT_LINES, parse_touch_lines

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}

TOUCH_YAML = """
tap:
  head: ["はい、マスター。お呼びでしょうか"]
  chest: ["ひゃっ……マ、マスター"]
stroke:
  head: ["……マスター。少しだけ、このままでも"]
ticklish: ["マスター、くすぐったいです"]
enough: ["お戯れはそのくらいに……"]
"""


class QuietLLM:
    """LLM は呼ばれない想定(触れ合いのセリフは固定)。呼ばれたら分かるように覚える。"""

    def __init__(self) -> None:
        self.calls = 0

    async def stream_chat(self, messages, *, model=None) -> AsyncIterator[str]:
        self.calls += 1
        yield "はい。"

    async def is_reachable(self) -> bool:
        return True


def _write_pack(root: Path, touch_yaml: str | None = TOUCH_YAML) -> Path:
    pack = root / "characters" / "eva"
    (pack / "persona").mkdir(parents=True)
    (pack / "character.yaml").write_text(
        "schema_version: 1\nid: eva\ndisplay_name: エヴァ\n", encoding="utf-8"
    )
    (pack / "persona" / "persona.md").write_text("テスト人格。", encoding="utf-8")
    if touch_yaml is not None:
        (pack / "persona" / "touch.yaml").write_text(touch_yaml, encoding="utf-8")
    return pack


def _client(tmp_path: Path, active: str = "eva", extra: str = "") -> TestClient:
    (tmp_path / "config.yaml").write_text(
        f"character:\n  active: {active}\n{extra}", encoding="utf-8"
    )
    settings = Settings.load(data_dir=tmp_path)
    return TestClient(create_app(settings=settings, token=TOKEN, dev=True, llm=QuietLLM()))


def _touch(c: TestClient, part: str, gesture: str = "tap", **kw: object) -> dict:
    r = c.post("/v1/touch", headers=H, json={"part": part, "gesture": gesture, **kw})
    assert r.status_code == 200, r.text
    return r.json()


# --- touch.yaml ---


def test_parse_touch_lines_reads_parts_and_falls_back_to_body():
    lines = parse_touch_lines({"tap": {"head": "はい", "body": ["ん?"]}, "wake": ["ふぁ"]})
    assert lines.for_part("tap", "head") == ["はい"]
    assert lines.for_part("tap", "leg") == ["ん?"]  # 部位に無ければ体のセリフ
    assert lines.wake == ["ふぁ"]
    assert lines.refuse_parts == frozenset()


@pytest.mark.parametrize(
    "data",
    [
        {"tap": {"tail": ["?"]}},  # 知らない部位
        {"tap": {"head": ["あ" * 61]}},  # 長すぎる文
        {"mood": {"happy": ["?"]}},  # 知らない気持ちの組
        {"refuse_parts": ["wing"]},
        ["tap"],  # 欄ではなく並び
    ],
)
def test_parse_touch_lines_rejects_mistakes(data):
    with pytest.raises(ValueError):
        parse_touch_lines(data)


def test_broken_touch_yaml_makes_pack_invalid_with_reason(tmp_path: Path):
    pack = _write_pack(tmp_path, "tap:\n  tail: ['?']\n")
    loaded = load_pack(pack)
    assert not loaded.valid
    assert "tail" in (loaded.error or "")


def test_pack_without_touch_yaml_is_valid(tmp_path: Path):
    loaded = load_pack(_write_pack(tmp_path, None))
    assert loaded.valid and loaded.touch is None


# --- POST /v1/touch ---


def test_tap_returns_pack_line_for_part(tmp_path: Path):
    _write_pack(tmp_path)
    with _client(tmp_path) as c:
        r = _touch(c, "head")
        assert r["line"] == "はい、マスター。お呼びでしょうか"
        assert r["stage"] == "normal"
        assert r["spoke"] is False  # 声はオフ(既定)


def test_part_missing_in_pack_uses_default_line(tmp_path: Path):
    _write_pack(tmp_path)
    with _client(tmp_path) as c:
        assert _touch(c, "hand")["line"] in DEFAULT_LINES.for_part("tap", "hand")


def test_repeated_taps_raise_stage_then_go_quiet(tmp_path: Path):
    _write_pack(tmp_path)
    with _client(tmp_path) as c:
        stages = [_touch(c, "arm") for _ in range(8)]
    assert [s["stage"] for s in stages[:3]] == ["normal"] * 3
    assert stages[3]["line"] == "マスター、くすぐったいです"
    assert stages[6]["line"] == "お戯れはそのくらいに……"
    assert stages[6]["face"] == "angry"
    # 「そのくらいに」のあとはしばらく表情だけ
    assert stages[7]["line"] is None


def test_strokes_are_not_counted_as_repeats(tmp_path: Path):
    _write_pack(tmp_path)
    with _client(tmp_path) as c:
        results = [_touch(c, "head", "stroke", strokes=4) for _ in range(8)]
    assert all(r["stage"] == "normal" for r in results)
    assert results[0]["line"] == "……マスター。少しだけ、このままでも"


def test_no_line_while_speaking(tmp_path: Path):
    _write_pack(tmp_path)
    with _client(tmp_path) as c:
        assert _touch(c, "head", speaking=True)["line"] is None


def test_generic_mode_has_no_line(tmp_path: Path):
    _write_pack(tmp_path)
    with _client(tmp_path, active="none") as c:
        r = _touch(c, "head")
    assert r == {"line": None, "face": None, "stage": "normal", "spoke": False}


def test_bad_part_is_rejected(tmp_path: Path):
    _write_pack(tmp_path)
    with _client(tmp_path) as c:
        r = c.post("/v1/touch", headers=H, json={"part": "tail", "gesture": "tap"})
        assert r.status_code == 422


def test_refuse_parts_can_be_set_per_character(tmp_path: Path):
    _write_pack(tmp_path, "refuse_parts: [leg]\nrefusal: ['そちらはご遠慮くださいませ']\n")
    with _client(tmp_path) as c:
        assert _touch(c, "leg")["line"] == "そちらはご遠慮くださいませ"
        assert _touch(c, "head")["line"] != "そちらはご遠慮くださいませ"


# --- 疑似感情 ---


def _feelings(c: TestClient) -> list[str]:
    return [f["kind"] for f in c.get("/v1/affect", headers=H).json()["feelings"]]


def _touch_oxytocin(db: Path) -> list[float]:
    with sqlite3.connect(db) as conn:
        rows = conn.execute(
            "SELECT amount FROM affect_pulses WHERE source = 'touch' AND hormone = 'oxytocin'"
        ).fetchall()
    return [r[0] for r in rows]


def test_stroke_makes_shy_and_raises_oxytocin_up_to_daily_cap(tmp_path: Path):
    _write_pack(tmp_path)
    # 上限を 1 回分ちょっとにして、2 回目で頭打ちになるのを確かめる
    extra = "touch:\n  stroke_oxytocin: 0.05\n  oxytocin_daily_max: 0.07\n"
    with _client(tmp_path, extra=extra) as c:
        _touch(c, "head", "stroke", strokes=3)
        assert "shy" in _feelings(c)
        for _ in range(4):
            _touch(c, "head", "stroke", strokes=3)
        db = c.app.state.store.path
    amounts = _touch_oxytocin(db)
    assert amounts, "撫でたらオキシトシンが上がる"
    # 効きやすさを掛けた量の合計が上限を大きく超えない(上限に届いたら上げない)
    assert sum(amounts) <= 0.07 + 0.05 * 2


def test_intimate_part_is_accepted_with_surprise_and_shy(tmp_path: Path):
    _write_pack(tmp_path)
    with _client(tmp_path) as c:
        r = _touch(c, "chest")
        assert r["line"] == "ひゃっ……マ、マスター"  # 断らない
        kinds = _feelings(c)
    assert "surprise" in kinds and "shy" in kinds
    assert "irritation" not in kinds
