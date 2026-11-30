"""疑似感情 PR2 のテスト:気持ち(feelings.py)・ルール(rules.py)・内面メモ(memo.py)と、
engine.py の on_turn / on_reply / feel、プロンプトと観測ログへの反映(ADR 0118、学習ノート 19)。
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.emotion import body, feelings, memo, rules
from sentinel_core.emotion.engine import AffectEngine
from sentinel_core.emotion.feelings import Feeling
from sentinel_core.emotion.rules import Context
from sentinel_core.expression import TurnExpression
from sentinel_core.memory.store import Store
from sentinel_core.settings import Settings

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}
JST = timezone(timedelta(hours=9))


def _params() -> body.BodyParams:
    p = body.params_from({})
    return body.BodyParams(**{**p.__dict__, "tz": JST})


def _at(day: int, hh: int, mm: int = 0) -> datetime:
    return datetime(2026, 12, 1 + day, hh, mm, tzinfo=JST)


def _rest_levels(now: datetime) -> dict[str, float]:
    return body.levels(body.BodyState(), now, _params())


# --- 気持ち(feelings.py) ---


def test_all_kinds_are_consistent():
    for name, k in feelings.KINDS.items():
        assert k.half_life_min > 0, name
        assert all(-1 <= x <= 1 for x in k.pad), name
        assert set(k.gains) <= set(body.HORMONES), name
        assert set(k.secretes) <= set(body.PULSED), name  # リズムのものは出せない


def test_gain_follows_body_and_is_clamped():
    p = _params()
    now = _at(0, 12)
    lv = _rest_levels(now)
    # 基準点にいれば、ほぼ等倍
    assert feelings.gain("joy", {**lv, "dopamine": 0.5}, p) == pytest.approx(1.0)
    # セロトニンが低いと、悲しみを感じやすい
    low = feelings.gain("sadness", {**lv, "serotonin": 0.3}, p)
    assert low > feelings.gain("sadness", {**lv, "serotonin": 0.6}, p)
    # 極端でも 0.3〜2.0 に収まる
    assert feelings.gain("jealousy", {**lv, "oxytocin": 1.0, "serotonin": 0.0}, p) == 2.0
    assert feelings.gain("joy", {**lv, "dopamine": -5.0}, p) == 0.3


def test_current_combines_same_kind_and_target_and_fades():
    now = _at(0, 12)
    fs = [
        Feeling("a", "joy", 0.5, now, 15, "マスター", "褒められた"),
        Feeling("b", "joy", 0.5, now, 15, "マスター", "帰ってきた"),
        Feeling("c", "joy", 0.3, now, 15, None, "自分で"),
        Feeling("d", "worry", 0.9, now - timedelta(hours=10), 60, "マスター", "昔の心配"),
    ]
    cur = feelings.current(fs, now)
    assert [(c.kind, c.target) for c in cur] == [("joy", "マスター"), ("joy", None)]
    assert cur[0].intensity == pytest.approx(0.75)  # 1 − (1−.5)(1−.5)。足し算の 1.0 にならない
    assert cur[0].reasons == ("褒められた", "帰ってきた")
    # 15分(半減期)後には半分ほど
    later = feelings.current(fs, now + timedelta(minutes=15))
    assert later[0].intensity == pytest.approx(1 - 0.75 * 0.75)


def test_pad_summary_adds_feelings_to_body():
    now = _at(0, 12)
    sad = feelings.current([Feeling("a", "sadness", 0.8, now, 60, "マスター")], now)
    p, a, d = feelings.pad_summary((0.2, -0.2, 0.1), sad)
    assert p < 0.2 and d < 0.1
    assert feelings.pad_summary((0.2, -0.2, 0.1), []) == (0.2, -0.2, 0.1)


# --- ルール(rules.py) ---


def _kinds(found: list[rules.Appraisal]) -> set[str]:
    return {a.kind for a in found}


def test_word_rules_and_negation():
    ctx = Context()
    assert _kinds(rules.appraise_text("ありがとう、助かった", ctx)) == {"gratitude", "joy"}
    assert "worry" in _kinds(rules.appraise_text("今日は疲れた", ctx))
    assert "worry" not in _kinds(rules.appraise_text("全然疲れてないよ", ctx))
    assert "worry" not in _kinds(rules.appraise_text("疲れないように休む", ctx))
    assert rules.appraise_text("今日はいい天気", ctx) == []


def test_jealousy_needs_known_person_and_fun_words():
    ctx = Context(known_people=("佐藤さん", "マスター"))
    found = rules.appraise_text("佐藤さんと一緒にご飯に行って楽しかった", ctx)
    j = [a for a in found if a.kind == "jealousy"]
    assert len(j) == 1 and j[0].target == "佐藤さん" and j[0].rule == "jealous:佐藤さん"
    # 名前だけ、楽しそうな言葉だけでは出ない
    assert "jealousy" not in _kinds(rules.appraise_text("佐藤さんから電話があった", ctx))
    assert "jealousy" not in _kinds(rules.appraise_text("一緒にご飯を食べた", Context()))


def test_time_rules():
    assert _kinds(rules.appraise_time(Context(gap_hours=24 * 8))) == {"joy", "loneliness"}
    assert _kinds(rules.appraise_time(Context(gap_hours=30))) == {"joy"}
    assert rules.appraise_time(Context(gap_hours=1)) == []
    assert rules.appraise_time(Context(gap_hours=None)) == []  # 初めて会うとき
    assert _kinds(rules.appraise_time(Context(late_night=True, streak_hours=4))) == {"worry"}


def test_tags_are_weak_and_deduplicated():
    found = rules.appraise_tags(["joy", "joy", "neutral", "sorrow"])
    assert [a.kind for a in found] == ["joy", "sadness"]
    assert all(a.strength == pytest.approx(0.15) and a.target is None for a in found)


def test_turn_expression_keeps_tags():
    expr = TurnExpression()
    expr.feed("[joy]おかえりなさいませ。[sorrow]少し")
    expr.feed("寂しかったです。")
    expr.flush()
    assert expr.tags == ["joy", "sorrow"]


# --- 内面メモ(memo.py) ---


def test_memo_uses_words_not_numbers_and_keeps_the_line():
    now = _at(0, 12)
    cur = feelings.current(
        [
            Feeling("a", "loneliness", 0.7, now, 120, "マスター", "長いあいだ会えなかった"),
            Feeling("b", "jealousy", 0.2, now, 60, "佐藤さん", "楽しそうな話"),
        ],
        now,
    )
    text = memo.compose("エヴァ", _rest_levels(now), _params(), cur)
    assert text.startswith("## エヴァの今の内側")
    assert "マスターへの寂しさをはっきりと感じている(長いあいだ会えなかった)" in text
    assert "佐藤さんへの嫉妬を少し感じている" in text
    assert "縛ったり" in text and "手伝いを断ったりはしない" in text
    assert not any(ch.isdigit() for ch in text)  # 数値は書かない


def test_memo_without_feelings_is_calm_and_short():
    now = _at(0, 12)
    text = memo.compose("エヴァ", _rest_levels(now), _params(), [])
    assert "特に強いものはなく" in text and "落ち着いている" in text
    assert len(text) < 300  # 内面メモは小さく(num_ctx を食わない)


# --- 保存(engine.py) ---


class Clock:
    def __init__(self, t: datetime) -> None:
        self.t = t

    def __call__(self) -> datetime:
        return self.t


def _engine(tmp_path: Path, clock: Clock) -> AffectEngine:
    store = Store(tmp_path / "s.db")
    return AffectEngine(store.path, lambda cid: _params() if cid == "eva" else None, clock=clock)


def _rows(tmp_path: Path, sql: str) -> list[tuple]:
    with sqlite3.connect(tmp_path / "s.db") as c:
        return c.execute(sql).fetchall()


def test_on_turn_makes_feelings_with_secretion(tmp_path: Path):
    clock = Clock(_at(0, 12).astimezone(UTC))
    eng = _engine(tmp_path, clock)
    made = eng.on_turn("eva", "ありがとう", "m1")
    assert {m["kind"] for m in made} == {"gratitude", "joy"}
    # 気持ちには出どころ(ルール名)と発言 ID が残る
    assert set(_rows(tmp_path, "SELECT source, message_id FROM affect_feelings")) == {
        ("rule:thanks", "m1")
    }
    # 気持ちが出したホルモンは、その気持ちの ID とつながっている
    linked = _rows(tmp_path, "SELECT hormone, emotion_id FROM affect_pulses")
    ids = {m["id"] for m in made}
    assert linked and all(eid in ids for _, eid in linked)
    snap = eng.snapshot("eva", "エヴァ")
    assert snap is not None
    assert snap["hormones"]["oxytocin"]["value"] > snap["hormones"]["oxytocin"]["set_point"]
    assert snap["feelings"][0]["kind"] == "gratitude"
    assert "感謝" in snap["memo"]


def test_on_turn_cooldown(tmp_path: Path):
    clock = Clock(_at(0, 12))
    eng = _engine(tmp_path, clock)
    assert eng.on_turn("eva", "ありがとう")
    clock.t += timedelta(minutes=3)
    assert eng.on_turn("eva", "ありがとう") == []  # 続けて言われても、すぐには重ねない
    clock.t += timedelta(minutes=10)
    assert eng.on_turn("eva", "ありがとう")


def test_reunion_after_long_gap_and_long_work(tmp_path: Path):
    clock = Clock(_at(0, 12))
    eng = _engine(tmp_path, clock)
    assert eng.on_turn("eva", None) == []  # 初めて会うときは「久しぶり」にならない
    clock.t += timedelta(days=8)
    kinds = {m["kind"] for m in eng.on_turn("eva", None)}
    assert kinds == {"joy", "loneliness"}  # 同じルールから2つ(間を空ける判定で片方を落とさない)
    # 20分おきに3時間話し続けると、休んでいないことを心配する
    sources: set[str] = set()
    for _ in range(10):
        clock.t += timedelta(minutes=20)
        sources |= {m["source"] for m in eng.on_turn("eva", "続きをやろう")}
    assert "rule:long_work" in sources
    # 40分空けると、話し続けている区間は切れる(すぐには心配しない)
    clock.t += timedelta(hours=3)
    assert all(m["source"] != "rule:long_work" for m in eng.on_turn("eva", "再開"))


def test_low_serotonin_makes_sadness_stronger(tmp_path: Path):
    clock = Clock(_at(0, 12))
    eng = _engine(tmp_path, clock)
    calm = eng.feel("eva", "sadness", 0.4)
    assert calm is not None
    (tmp_path / "b").mkdir()
    eng2 = _engine(tmp_path / "b", clock)
    eng2.pulse("eva", "serotonin", -0.3, source="test")
    low = eng2.feel("eva", "sadness", 0.4)
    assert low is not None and low["intensity"] > calm["intensity"]


def test_on_reply_and_unknown_kind(tmp_path: Path):
    eng = _engine(tmp_path, Clock(_at(0, 12)))
    made = eng.on_reply("eva", ["joy", "neutral"], "m2")
    assert [m["source"] for m in made] == ["tag:joy"]
    assert eng.on_reply(None, ["joy"]) == []
    with pytest.raises(ValueError):
        eng.feel("eva", "anger", 0.5)


def test_faded_feelings_are_pruned_after_two_days(tmp_path: Path):
    clock = Clock(_at(0, 12))
    eng = _engine(tmp_path, clock)
    eng.on_turn("eva", "ありがとう")
    clock.t += timedelta(hours=12)
    eng.on_turn("eva", None)
    assert (
        _rows(tmp_path, "SELECT count(*) FROM affect_feelings WHERE source='rule:thanks'")[0][0]
        == 2
    )  # 薄れても、その日は残す
    clock.t += timedelta(days=3)
    eng.on_turn("eva", None)
    assert _rows(tmp_path, "SELECT count(*) FROM affect_feelings WHERE source='rule:thanks'") == [
        (0,)
    ]


def test_inner_state_summary(tmp_path: Path):
    eng = _engine(tmp_path, Clock(_at(0, 12)))
    eng.on_turn("eva", "疲れた")
    got = eng.inner_state("eva", "エヴァ")
    assert got is not None
    text, summary = got
    assert "心配" in text
    assert summary["feelings"][0]["kind"] == "worry"
    assert set(summary["hormones"]) == set(body.HORMONES) and len(summary["pad"]) == 3
    assert eng.inner_state(None, "x") is None


# --- API・プロンプト・観測ログ ---


class RecordingLLM:
    """送られたメッセージを覚え、決まった返事(感情タグ付き)を返す。"""

    def __init__(self) -> None:
        self.calls: list[list[dict[str, str]]] = []
        self.last_usage: dict[str, int] | None = None

    async def stream_chat(self, messages, *, model=None) -> AsyncIterator[str]:
        self.calls.append(messages)
        yield "[joy]おかえりなさいませ、マスター。"

    async def is_reachable(self) -> bool:
        return True


def _write_pack(root: Path, cid: str) -> None:
    pack = root / "characters" / cid
    (pack / "persona").mkdir(parents=True)
    (pack / "character.yaml").write_text(
        f"schema_version: 1\nid: {cid}\ndisplay_name: エヴァ\n", encoding="utf-8"
    )
    (pack / "persona" / "persona.md").write_text("テスト人格。", encoding="utf-8")


def test_api_feel_and_memo_in_prompt_and_turn_log(tmp_path: Path):
    _write_pack(tmp_path, "eva")
    (tmp_path / "config.yaml").write_text("character:\n  active: eva\n", encoding="utf-8")
    settings = Settings.load(data_dir=tmp_path)
    llm = RecordingLLM()
    app = create_app(settings=settings, token=TOKEN, dev=True, llm=llm)
    with TestClient(app) as c:
        r = c.post("/v1/affect/feel", headers=H, json={"kind": "curiosity", "strength": 0.5})
        assert r.status_code == 200
        assert r.json()["affect"]["feelings"][0]["label"] == "好奇心"
        assert "エヴァの今の内側" in r.json()["affect"]["memo"]
        bad = c.post("/v1/affect/feel", headers=H, json={"kind": "anger", "strength": 0.5})
        assert bad.status_code == 422
        with c.websocket_connect(f"/v1/stream?token={TOKEN}") as ws:
            c.post("/v1/chat", headers=H, json={"content": "ただいま"})
            while ws.receive_json()["type"] not in ("message_done", "notice"):
                pass
        snap = c.get("/v1/affect", headers=H).json()
    system = llm.calls[0][0]["content"]
    # 人格 → 内面メモ の順。帰宅の喜び・安心が言葉で入っている
    assert system.index("テスト人格。") < system.index("## エヴァの今の内側")
    assert "マスターが帰ってきた" in system
    with sqlite3.connect(settings.db_path) as db:
        (affect,) = db.execute("SELECT affect FROM turn_logs").fetchone()
        sources = {r[0] for r in db.execute("SELECT source FROM affect_feelings")}
    logged = json.loads(affect)
    assert {"pad", "hormones", "feelings"} <= set(logged)
    assert {"rule:home", "manual", "tag:joy"} <= sources  # 返答の [joy] も弱く残る
    assert any(f["kind"] == "joy" for f in snap["feelings"])
