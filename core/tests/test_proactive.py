"""エヴァから話しかける機能(ADR 0124 PR1)のテスト。

- presence: 席を外して戻った・作業が続いている の見分け
- triggers: 一日のはじめ・終わり、おかえり、長く作業 のきっかけ
- gate: 静かな時間帯・会話のあと・あとで・全画面・隠している・間隔(無視で延びる)・1日の上限
- 設定(歯車の値)の確かめ
- 見回りの係: 話したら会話に残して WS で送る、返事・無視・「静かにして」の記録、API
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sentinel_core.api.app import create_app
from sentinel_core.proactive import gate, triggers
from sentinel_core.proactive.config import VOLUMES, ProactiveConfig, ProactiveSettings, parse_hhmm
from sentinel_core.proactive.lines import describe_minutes
from sentinel_core.proactive.presence import PresenceReport, PresenceTracker, PresenceView
from sentinel_core.proactive.service import local_now, snooze_word
from sentinel_core.settings import Settings

TOKEN = "test-token"
H = {"X-Sentinel-Token": TOKEN}
CFG = ProactiveConfig()
QUIET = (0, 8 * 60)  # 0:00〜8:00(2026-12-13 に決めた初期値)


def at(hour: int, minute: int = 0, day: int = 13) -> datetime:
    """PC の時刻(タイムゾーン付き)。"""
    return datetime(2026, 12, day, hour, minute).astimezone()


# --- presence ---


def test_presence_return_and_active_since() -> None:
    p = PresenceTracker(away_min=5, stale_min=3)
    p.update(PresenceReport(idle_seconds=10), at(9, 0))
    v = p.view(at(9, 0))
    assert v.known and v.active_since is not None and v.last_return is None
    # 40分席を外す(idle が増えていく)
    p.update(PresenceReport(idle_seconds=40 * 60), at(9, 40))
    assert p.view(at(9, 40)).idle_min >= 40
    assert p.view(at(9, 40)).active_since is None  # 離れている間は「作業中」と言わない
    # 戻ってきた
    p.update(PresenceReport(idle_seconds=5), at(9, 41))
    v = p.view(at(9, 41))
    assert v.last_return is not None and v.last_return.away_min == pytest.approx(41, abs=1)
    assert v.active_since == at(9, 41) - timedelta(seconds=5)


def test_presence_goes_stale() -> None:
    p = PresenceTracker(away_min=5, stale_min=3)
    p.update(PresenceReport(idle_seconds=0, fullscreen=True), at(10))
    assert p.view(at(10, 2)).fullscreen
    assert not p.view(at(10, 4)).known  # シェルから知らせが来なくなった


# --- triggers ---


def ctx(
    now: datetime, presence: PresenceView | None = None, **kw: object
) -> triggers.TriggerContext:
    base = dict(
        now=now,
        presence=presence or PresenceView(known=True, idle_min=0, active_since=now),
        quiet=QUIET,
        used_keys=frozenset(),
        last_talk_at=None,
        last_user_at=None,
        cfg=CFG,
    )
    base.update(kw)
    return triggers.TriggerContext(**base)  # type: ignore[arg-type]


def names(c: triggers.TriggerContext) -> set[str]:
    return {x.trigger for x in triggers.find(c)}


def test_quiet_hours_and_day_begin() -> None:
    assert triggers.in_quiet(at(3), QUIET) and not triggers.in_quiet(at(8), QUIET)
    assert triggers.in_quiet(at(23, 30), (23 * 60, 7 * 60))  # 日をまたぐ
    assert not triggers.in_quiet(at(3), (0, 0))  # 始まり=終わりなら静かな時間帯なし
    assert triggers.day_begin(at(9), QUIET) == at(8)
    assert triggers.day_begin(at(2), QUIET) == at(8, day=12)  # 夜中は前の日の続き


def test_day_start_only_once_and_not_after_talking() -> None:
    assert "day_start" in names(ctx(at(9)))
    assert "day_start" not in names(ctx(at(7)))  # 静かな時間帯は言わない
    assert "day_start" not in names(ctx(at(9), last_talk_at=at(8, 30)))  # 今日もう話した
    assert "day_start" in names(ctx(at(9), last_talk_at=at(23, day=12)))  # 話したのは昨日
    assert "day_start" not in names(ctx(at(9), used_keys=frozenset({"day_start:2026-12-13"})))
    away = PresenceView(known=True, idle_min=20)
    assert "day_start" not in names(ctx(at(9), presence=away))  # PC の前にいない


def test_day_end_before_quiet_hours() -> None:
    assert "day_end" in names(ctx(at(23, 40)))
    assert "day_end" not in names(ctx(at(23, 0)))
    assert "day_end" not in names(ctx(at(0, 10, day=14)))  # もう静かな時間帯


def test_welcome_back_and_long_work() -> None:
    from sentinel_core.proactive.presence import Return

    r = Return(at=at(14, 0), away_min=45)
    p = PresenceView(known=True, idle_min=1, active_since=at(14, 0), last_return=r)
    c = ctx(at(14, 2), presence=p)
    got = {x.trigger: x for x in triggers.find(c)}
    assert got["welcome_back"].line_key == "proactive_welcome_back"
    # 戻ってから時間がたったら言わない
    assert "welcome_back" not in names(ctx(at(14, 20), presence=p))
    # 長く離れていたら長さも言う
    r2 = Return(at=at(14, 0), away_min=150)
    got2 = triggers.find(ctx(at(14, 1), presence=replace(p, last_return=r2)))
    wb = next(x for x in got2 if x.trigger == "welcome_back")
    assert wb.summary == "2時間半" and wb.line_key == "proactive_welcome_back_long"
    # 夜をまたいだ戻りは「おはよう」に任せる
    r3 = Return(at=at(9, 0), away_min=600)
    assert "welcome_back" not in names(ctx(at(9, 1), presence=replace(p, last_return=r3)))
    # 90分続けて作業
    worker = PresenceView(known=True, idle_min=0, active_since=at(12, 0))
    lw = [x for x in triggers.find(ctx(at(13, 35), presence=worker)) if x.trigger == "long_work"]
    assert lw and lw[0].summary == "1時間半"
    assert "long_work" not in names(ctx(at(13, 0), presence=worker))


def test_presence_unknown_uses_recent_chat() -> None:
    unknown = PresenceView(known=False)
    assert "day_start" not in names(ctx(at(9), presence=unknown))
    assert "day_start" in names(ctx(at(9), presence=unknown, last_user_at=at(8, 50)))


# --- gate ---


def state(now: datetime, **kw: object) -> gate.GateState:
    base = dict(
        now=now,
        cfg=CFG,
        enabled=True,
        volume=VOLUMES["normal"],
        quiet=QUIET,
        fullscreen_quiet=True,
        presence=PresenceView(known=True, idle_min=0),
        busy=False,
        last_user_at=None,
        snoozed_until=None,
        last_spoken_at=None,
        ignored_in_row=0,
        today_count=0,
        today_feeling=0,
        muted=frozenset(),
        trigger_on=frozenset({"reminder", "plan", "welcome_back", "day", "long_work"}),
    )
    base.update(kw)
    return gate.GateState(**base)  # type: ignore[arg-type]


LONG = triggers.Candidate("long_work", "lw", "proactive_long_work")
REMIND = triggers.Candidate("reminder", "r1", "proactive_reminder")
PLAN = triggers.Candidate("plan", "p1", "proactive_plan")
DAY = triggers.Candidate("day_start", "d1", "proactive_day_start")


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"enabled": False}, "off"),
        ({"volume": VOLUMES["off"]}, "off"),
        ({"now": at(3)}, "quiet_hours"),
        ({"last_user_at": at(9, 55)}, "after_chat"),
        ({"snoozed_until": at(11)}, "snoozed"),
        ({"presence": PresenceView(known=True, idle_min=0, fullscreen=True)}, "fullscreen"),
        ({"presence": PresenceView(known=True, idle_min=9)}, "away"),
        ({"last_spoken_at": at(9, 30)}, "interval"),
        ({"today_count": 6}, "daily_max"),
        ({"muted": frozenset({"long_work"})}, "muted"),
        ({"busy": True}, "busy"),
    ],
)
def test_gate_silences(kw: dict[str, object], reason: str) -> None:
    s = state(**({"now": at(10)} | kw))
    v = gate.decide([LONG], s)
    assert v.candidate is None and v.reason == reason
    # リマインダーは静かな時間帯でも何でも通す(返事を作っている最中だけは待つ)
    if reason != "busy":
        assert gate.decide([LONG, REMIND], s).candidate == REMIND


def test_gate_picks_priority_and_hidden_lets_plans_through() -> None:
    assert gate.decide([LONG, DAY], state(at(10))).candidate == DAY
    hidden = state(at(10), presence=PresenceView(known=True, idle_min=0, avatar_visible=False))
    assert gate.decide([LONG], hidden).reason == "hidden"
    assert gate.decide([LONG, PLAN], hidden).candidate == PLAN


def test_gate_backoff_when_ignored() -> None:
    # ふつう = 60分。2回続けて無視されたら 4倍 = 240分あける
    s = state(at(12), last_spoken_at=at(10), ignored_in_row=2)
    assert gate.interval_minutes(s) == 240
    assert gate.decide([LONG], s).reason == "interval"
    assert gate.interval_minutes(replace(s, ignored_in_row=5)) == 240  # 4倍で止まる
    assert gate.decide([LONG], replace(s, ignored_in_row=0)).candidate == LONG


def test_gate_respects_trigger_toggles() -> None:
    assert gate.decide([DAY], state(at(10), trigger_on=frozenset({"long_work"}))).reason == (
        "no_trigger"
    )


# --- 設定 ---


class FakeKV:
    def __init__(self) -> None:
        self.d: dict[str, str] = {}

    def get_state(self, key: str) -> str | None:
        return self.d.get(key)

    def set_state(self, key: str, value: str) -> None:
        self.d[key] = value


def test_settings_defaults_and_update() -> None:
    s = ProactiveSettings(FakeKV())
    j = s.to_json()
    assert j["quiet_start"] == "00:00" and j["quiet_end"] == "08:00" and j["volume"] == "normal"
    s.update({"volume": "low", "quiet_end": "7:30", "triggers": {"feeling": False}})
    assert s.volume() == VOLUMES["low"] and s.quiet_hours() == (0, 450)
    assert not s.trigger_on("feeling") and s.trigger_on("day")
    for bad in ({"volume": "loud"}, {"quiet_start": "25:00"}, {"triggers": {"x": True}}, {"y": 1}):
        with pytest.raises(ValueError):
            s.update(bad)
    assert parse_hhmm("24:00") == 0


def test_small_helpers() -> None:
    assert describe_minutes(95) == "1時間半" and describe_minutes(30) == "30分"
    assert snooze_word("静かにして", replying=False)
    assert not snooze_word("あとで", replying=False)  # ふだんの「あとで」は合図にしない
    assert snooze_word("あとでね", replying=True)
    assert not snooze_word("静かにしてって言ったのに、あの話の続きを聞かせて", replying=False)


# --- 見回りの係(アプリを通して) ---


class QuietLLM:
    """reply をそのまま返す LLM。届いた合図(最後の user の発言)を覚える。"""

    def __init__(self, reply: str = "マスター、マスター、少し休みましょう。") -> None:
        # 既定は口調の検査に落ちる文(「マスター」2回)。決まったセリフに替わることを確かめる
        self.reply = reply
        self.cues: list[str] = []

    async def stream_chat(self, messages, *, model=None) -> AsyncIterator[str]:
        self.cues.append(messages[-1]["content"])
        yield self.reply

    async def is_reachable(self) -> bool:
        return True


class Clock:
    def __init__(self, t: datetime) -> None:
        self.t = t

    def __call__(self) -> datetime:
        return self.t


def _client(
    tmp_path: Path, clock: Clock, active: str = "eva", llm: QuietLLM | None = None
) -> TestClient:
    pack = tmp_path / "characters" / "eva"
    (pack / "persona").mkdir(parents=True)
    (pack / "character.yaml").write_text(
        "schema_version: 1\nid: eva\ndisplay_name: エヴァ\n"
        'lines:\n  proactive_long_work: "{summary}もお仕事ですね"\n',
        encoding="utf-8",
    )
    (pack / "persona" / "persona.md").write_text("テスト人格。", encoding="utf-8")
    (tmp_path / "config.yaml").write_text(
        f"character:\n  active: {active}\nproactive:\n  tick_seconds: 0\n", encoding="utf-8"
    )
    settings = Settings.load(data_dir=tmp_path)
    app = create_app(settings=settings, token=TOKEN, dev=True, llm=llm or QuietLLM())
    app.state.proactive._clock = clock  # 時計を差し替える(見回りは tick() を直接呼ぶ)
    client = TestClient(app)
    # 時間帯で結果が変わらないよう、静かな時間帯を無しにする
    r = client.patch(
        "/v1/proactive/settings", headers=H, json={"quiet_start": "00:00", "quiet_end": "00:00"}
    )
    assert r.status_code == 200, r.text
    return client


def _tick(c: TestClient) -> dict | None:
    return c.portal.call(c.app.state.proactive.tick)  # type: ignore[union-attr]


def test_service_long_work_speaks_and_records(tmp_path: Path) -> None:
    # 時計は今日の 10:00 から始める。本物の今から始めると、夜 21:40 以降に走らせたとき
    # 2時間20分進めた先が翌日になり、「一日のはじめの挨拶」が先に出てテストが落ちていた
    start = local_now().replace(hour=10, minute=0, second=0, microsecond=0)
    clock = Clock(start)
    with _client(tmp_path, clock) as c:
        c.app.state.store.ensure_session(None, "eva")  # noqa
        svc = c.app.state.proactive
        # 今日すでに話した(一日のはじめの挨拶はもう済んだ)ことにする
        sid = c.app.state.chat.current_session()
        c.app.state.store.add_message(sid, "assistant", "おはようございます", character_id="eva")
        # 発言の時刻は本物の時計で記録されるので、テストの時計(10:00)に合わせて読ませる
        store = c.app.state.store
        real_last = store.last_message_at
        store.last_message_at = lambda cid, role=None: start if real_last(cid, role) else None
        clock.t += timedelta(minutes=20)  # 会話のあとの静けさを過ぎる
        c.post("/v1/presence", headers=H, json={"idle_seconds": 0})
        assert _tick(c) is None  # まだ作業を始めたばかり
        for _ in range(60):  # 2分ごとの知らせで、2時間作業を続ける
            clock.t += timedelta(minutes=2)
            c.post("/v1/presence", headers=H, json={"idle_seconds": 3})
        with c.websocket_connect(f"/v1/stream?token={TOKEN}") as ws:
            event = _tick(c)
            assert event is not None and event["trigger"] == "long_work"
            # LLM の文が口調の検査に落ちたので、決まったセリフ(Pack の lines で上書き)になる
            assert event["line"] == "2時間もお仕事ですね" and event["source"] == "fixed"
            got = ws.receive_json()
            while got["type"] != "proactive":
                got = ws.receive_json()
            assert got["line"] == event["line"]
        # 会話の履歴に、エヴァの発言として残る
        hist = c.app.state.store.history(event["session_id"])
        assert hist[-1] == {"role": "assistant", "content": "2時間もお仕事ですね"}
        # 同じ作業の続きでは二度言わない
        for _ in range(60):
            clock.t += timedelta(minutes=2)
            c.post("/v1/presence", headers=H, json={"idle_seconds": 3})
        assert _tick(c) is None
        status = c.get("/v1/proactive", headers=H).json()
        assert status["today_count"] == 1 and status["recent"][0]["trigger"] == "long_work"
        assert svc.log.recent("eva", 1)[0]["reaction"] == "ignored"  # 5分以上返事がなかった


def test_reply_and_snooze_are_recorded(tmp_path: Path) -> None:
    clock = Clock(local_now())
    with _client(tmp_path, clock) as c:
        svc = c.app.state.proactive
        c.post("/v1/presence", headers=H, json={"idle_seconds": 0})
        event = _tick(c)
        assert event is not None and event["trigger"] == "day_start"
        assert c.portal.call(svc.tick) is None  # 二度は言わない
        r = c.post(
            "/v1/chat", headers=H, json={"content": "おはよう", "session_id": event["session_id"]}
        )
        assert r.status_code in (200, 202), r.text
        assert svc.log.recent("eva", 1)[0]["reaction"] == "replied"
        # 声かけのすぐあとの「あとで」は、しばらく黙っての合図
        cand = triggers.Candidate("welcome_back", "wb-test", "proactive_welcome_back")
        e2 = c.portal.call(svc.deliver, cand)
        assert e2 is not None
        c.post("/v1/chat", headers=H, json={"content": "あとで", "session_id": e2["session_id"]})
        assert svc.log.recent("eva", 1)[0]["reaction"] == "snoozed"
        assert svc.snoozed_until() is not None
        assert c.get("/v1/proactive", headers=H).json()["snoozed_until"] is not None
        c.post("/v1/proactive/resume", headers=H)
        assert svc.snoozed_until() is None


def test_try_and_settings_api(tmp_path: Path) -> None:
    clock = Clock(local_now())
    with _client(tmp_path, clock) as c:
        r = c.post("/v1/proactive/try", headers=H, json={"trigger": "welcome_back"})
        assert r.status_code == 200 and "2時間" in r.json()["line"]  # 決まったセリフ
        assert c.get("/v1/proactive", headers=H).json()["today_count"] == 0  # 試しは数えない
        assert c.post("/v1/proactive/try", headers=H, json={"trigger": "x"}).status_code == 422
        assert (
            c.patch("/v1/proactive/settings", headers=H, json={"volume": "loud"}).status_code == 422
        )
        r = c.post("/v1/proactive/snooze", headers=H, json={"minutes": 30})
        assert r.status_code == 200 and r.json()["snoozed_until"]


def test_no_character_means_no_talk(tmp_path: Path) -> None:
    clock = Clock(local_now())
    with _client(tmp_path, clock, active="none") as c:
        c.post("/v1/presence", headers=H, json={"idle_seconds": 0})
        assert _tick(c) is None
        assert c.get("/v1/proactive", headers=H).json()["reason"] == "no_character"


# --- 言葉づくり(PR3) ---


def test_check_line() -> None:
    from sentinel_core.proactive.composer import check_line

    assert check_line("「おかえりなさいませ、マスター。」", 80) == "おかえりなさいませ、マスター。"
    assert check_line("", 80) is None
    assert check_line("あ" * 81, 80) is None
    assert check_line("マスター、マスター。", 80) is None
    assert check_line("**休憩**しましょう", 80) is None
    assert check_line("- 休憩\n- 水分", 80) is None
    assert check_line("きっかけ: 朝です", 80) is None  # 合図を繰り返した


def test_llm_words_are_used(tmp_path: Path) -> None:
    clock = Clock(local_now())
    llm = QuietLLM("おはようございます、マスター。今日も良い日になりますように。")
    with _client(tmp_path, clock, llm=llm) as c:
        c.post("/v1/presence", headers=H, json={"idle_seconds": 0})
        event = _tick(c)
        assert event is not None and event["trigger"] == "day_start"
        assert event["source"] == "llm" and event["line"].startswith("おはようございます")
        assert "朝の挨拶" in llm.cues[-1] and "マスターの発言ではありません" in llm.cues[-1]
        assert c.app.state.proactive.log.recent("eva", 1)[0]["source"] == "llm"
        # 合図は会話の履歴に残さない(声かけの言葉だけが残る)
        hist = c.app.state.store.history(event["session_id"])
        assert all("括弧" not in m["content"] for m in hist)


def test_talking_while_composing_cancels(tmp_path: Path) -> None:
    clock = Clock(local_now())
    llm = QuietLLM("おはようございます、マスター。")
    with _client(tmp_path, clock, llm=llm) as c:
        svc = c.app.state.proactive
        c.post("/v1/presence", headers=H, json={"idle_seconds": 0})
        real = svc._quick_line

        async def slow(cue: str, timeout: float):  # 言葉を作っている間に話しかけられる
            svc.on_user_turn("ねえ")
            return await real(cue, timeout)

        svc._quick_line = slow
        assert _tick(c) is None
        assert c.get("/v1/proactive", headers=H).json()["reason"] == "interrupted"


# --- 記憶と気持ちのきっかけ(PR4) ---

PLAN_TODAY = {"id": "f1", "category": "plan", "content": "歯医者に行く", "expires_at": "2026-12-13"}
PLAN_TOMORROW = {"id": "f2", "category": "plan", "content": "面接", "expires_at": "2026-12-14"}
PLAN_YESTERDAY = {"id": "f3", "category": "promise", "content": "発表", "expires_at": "2026-12-12"}


def test_plan_and_follow_up_triggers() -> None:
    plans = (PLAN_TODAY, PLAN_TOMORROW, PLAN_YESTERDAY)
    morning = {c.key: c for c in triggers.find(ctx(at(9), plans=plans))}
    assert morning["plan:f1:day"].summary == "今日"
    assert "歯医者" in morning["plan:f1:day"].info["reason"]
    assert "plan:f2:eve" not in morning  # 明日の予定は夕方から
    assert "follow_up:f3" in morning
    evening = {c.key for c in triggers.find(ctx(at(19), plans=plans))}
    assert "plan:f2:eve" in evening
    # 一度言ったら(今日の記録にあれば)言わない
    used = frozenset({"plan:f1:day", "follow_up:f3"})
    assert not {"plan:f1:day", "follow_up:f3"} & {
        c.key for c in triggers.find(ctx(at(10), plans=plans, used_keys=used))
    }
    assert triggers.plan_window(at(9)) == ("2026-12-12", "2026-12-14")


def test_feeling_trigger() -> None:
    lonely = {"loneliness": 0.6, "joy": 0.9}
    got = [c for c in triggers.find(ctx(at(15), feelings=lonely)) if c.trigger == "feeling"]
    assert got and got[0].info["feeling"] == "loneliness"
    assert "責め" in got[0].info["reason"]  # 責めないようにと LLM に伝える
    # 最近話したばかり・気持ちが弱いときは言わない
    assert "feeling" not in names(ctx(at(15), feelings=lonely, last_talk_at=at(14)))
    assert "feeling" not in names(ctx(at(15), feelings={"loneliness": 0.2}))


class FakeAffect:
    def __init__(self) -> None:
        self.felt: list[tuple[str, float, str]] = []

    def snapshot(self, character_id, name=None):
        return {"feelings": [{"kind": "curiosity", "intensity": 0.7}]}

    def feel(self, character_id, kind, strength, *, reason="", source="manual"):
        self.felt.append((kind, strength, source))
        return {}


def test_service_plans_feelings_and_ignored_loneliness(tmp_path: Path) -> None:
    clock = Clock(local_now())
    with _client(tmp_path, clock) as c:
        svc = c.app.state.proactive
        today = clock.t.date()
        svc._plans = lambda a, b: [
            {"id": "f9", "category": "plan", "content": "歯医者", "expires_at": str(today)}
        ]
        affect = FakeAffect()
        svc._affect = affect
        c.post("/v1/presence", headers=H, json={"idle_seconds": 0})
        event = _tick(c)
        assert event is not None and event["trigger"] == "plan"  # 予定は朝の挨拶より先
        assert event["line"] == "マスター、今日のご予定、お忘れなく。"
        # 返事がないまま5分たつと「無視」になり、さみしさをごく弱く起こす
        clock.t += timedelta(minutes=6)
        c.post("/v1/presence", headers=H, json={"idle_seconds": 0})
        _tick(c)
        assert ("loneliness", 0.1, "proactive") in affect.felt
        assert svc._read_feelings("eva") == {"curiosity": 0.7}


def test_plan_facts_reads_only_plans_in_range(tmp_path: Path) -> None:
    import sqlite3

    clock = Clock(local_now())
    with _client(tmp_path, clock) as c:
        db = c.app.state.store.path
        with sqlite3.connect(db) as con:
            for fid, cat, day, status in [
                ("a", "plan", "2026-12-13", "active"),
                ("b", "promise", "2026-12-14", "active"),
                ("c", "plan", "2026-12-20", "active"),
                ("d", "preference", "2026-12-13", "active"),
                ("e", "plan", "2026-12-13", "forgotten"),
            ]:
                con.execute(
                    "INSERT INTO facts(id,category,content,expires_at,status,created_at,updated_at)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (
                        fid,
                        cat,
                        f"内容{fid}",
                        day,
                        status,
                        "2026-12-01T00:00:00Z",
                        "2026-12-01T00:00:00Z",
                    ),
                )
        got = c.app.state.longterm.plan_facts("2026-12-12", "2026-12-14")
        assert [r["id"] for r in got] == ["a", "b"]


# --- リマインダー(PR5) ---


def test_due_time() -> None:
    from sentinel_core.proactive.reminders import due_time

    now = at(22, 0)
    assert due_time("7:00", None, now) == at(7, 0, day=14)  # 過ぎていれば明日
    assert due_time("23時30分", None, now) == at(23, 30)
    assert due_time("7:30", "明後日", now) == at(7, 30, day=15)
    for bad, day in (("25:00", None), ("あさ", None), ("21:00", "今日"), ("7:00", "来週")):
        with pytest.raises(ValueError):
            due_time(bad, day, now)


def test_reminder_tool_and_firing(tmp_path: Path) -> None:
    from sentinel_core.agent.tool_step import _ACTION_WORDS
    from sentinel_core.tools.base import ToolContext

    assert _ACTION_WORDS.search("15時に教えて") and _ACTION_WORDS.search("明日7時に起こして")
    clock = Clock(local_now())
    with _client(tmp_path, clock) as c:
        svc = c.app.state.proactive
        tool = c.app.state.tools.get("system.set_reminder")
        tool._clock = clock
        due = clock.t + timedelta(minutes=30)
        r = c.portal.call(tool.run, {"time": f"{due:%H:%M}", "label": "会議"}, ToolContext())
        assert r.ok and "会議" in r.data["text"]
        listed = c.get("/v1/proactive/reminders", headers=H).json()["reminders"]
        assert [x["label"] for x in listed] == ["会議"]
        # 会話の直後でも、静かな時間帯でも、時刻が来たら鳴る
        svc.settings.update({"quiet_start": "00:00", "quiet_end": "23:59"})
        clock.t = due + timedelta(minutes=1)
        sid = c.app.state.chat.current_session()
        c.app.state.store.add_message(sid, "user", "いま話した", character_id="eva")
        event = _tick(c)
        assert event is not None and event["trigger"] == "reminder"
        assert event["line"] == "マスター、会議のお時間です。"
        assert c.get("/v1/proactive/reminders", headers=H).json()["reminders"] == []
        assert _tick(c) is None  # 二度は鳴らない


def test_late_reminder_and_cancel(tmp_path: Path) -> None:
    clock = Clock(local_now())
    with _client(tmp_path, clock) as c:
        svc = c.app.state.proactive
        svc.reminders.add("eva", clock.t - timedelta(hours=1), "")  # コアを閉じていた間に過ぎた
        keep = svc.reminders.add("eva", clock.t + timedelta(hours=3), "散歩")
        event = _tick(c)
        assert event is not None and event["line"].startswith("マスター、お約束のお時間を過ぎて")
        assert c.delete(f"/v1/proactive/reminders/{keep['id']}", headers=H).status_code == 200
        assert c.delete(f"/v1/proactive/reminders/{keep['id']}", headers=H).status_code == 404
        assert svc.reminders.pending("eva") == []


def test_hidden_avatar_notifies_only_reminders_and_plans(tmp_path: Path) -> None:
    clock = Clock(local_now())
    with _client(tmp_path, clock) as c:
        svc = c.app.state.proactive
        c.post("/v1/presence", headers=H, json={"idle_seconds": 0, "avatar_visible": False})
        svc.reminders.add("eva", clock.t - timedelta(minutes=1), "お茶")
        event = _tick(c)
        assert event is not None and event["trigger"] == "reminder" and event["notify"] is True
        # 隠しているとき、長く作業していても休憩の声かけは出さない
        for _ in range(50):
            clock.t += timedelta(minutes=2)
            c.post("/v1/presence", headers=H, json={"idle_seconds": 1, "avatar_visible": False})
        assert _tick(c) is None
        assert c.get("/v1/proactive", headers=H).json()["reason"] == "hidden"
