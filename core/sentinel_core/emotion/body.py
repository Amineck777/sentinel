"""体の層:疑似ホルモン7つ(ADR 0118 §1、学習ノート 19)。

DB にも時計にも触らない「計算だけ」のモジュール。保存は engine/、筋書きの再生は
scripts/affect_sim.py が受け持ち、どちらも同じ計算をここから呼ぶ
(実機とシミュレーターの結果を揃えるため)。

考え方:
- 各ホルモンは 0〜1 の値で、性格で決まる「基準点」を持つ。離れても半減期で基準点へ戻る(恒常性)
- 出来事は「パルス」(一時的な上げ下げ)として足す。値は「基準点 ＋ Σ パルス × 0.5^(経過/半減期)」
- メラトニンと、コルチゾールの朝の山は、時刻だけで決まる(1日のリズム)
- 睡眠圧は、起きて会話している間にたまり、長い無操作(眠り)で抜ける
- どれも「読むときに経過時間から求める」。裏で動き続ける処理はいらない
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, tzinfo
from typing import Any

# パルスで動くホルモン(出来事で上げ下げできるもの)
PULSED = ("dopamine", "serotonin", "oxytocin", "cortisol", "noradrenaline")
# 時刻と眠りだけで決まるもの(パルスは受けない)
RHYTHMIC = ("melatonin", "sleep_pressure")
HORMONES = PULSED + RHYTHMIC

# 画面・ログ・内面メモで使う日本語の名前
LABELS = {
    "dopamine": "ドーパミン",
    "serotonin": "セロトニン",
    "oxytocin": "オキシトシン",
    "cortisol": "コルチゾール",
    "noradrenaline": "ノルアドレナリン",
    "melatonin": "メラトニン",
    "sleep_pressure": "睡眠圧",
}

# このくらい小さくなったパルスは、もう効いていないとみなして捨ててよい
NEGLIGIBLE = 0.002


@dataclass(frozen=True)
class HormoneSpec:
    """ホルモン1つの性質。set_point = 落ち着く場所、half_life_min = 戻る速さ、
    reactivity = パルスの効きやすさ(性格。1 が標準、小さいほど動じにくい)。"""

    set_point: float
    half_life_min: float
    reactivity: float = 1.0


# 標準の値(Pack の affect: 欄で、キャラごとに上書きする)。半減期は ADR 0118 §1 の目安
DEFAULT_SPECS: dict[str, HormoneSpec] = {
    "dopamine": HormoneSpec(set_point=0.5, half_life_min=30),
    "serotonin": HormoneSpec(set_point=0.6, half_life_min=720),
    "oxytocin": HormoneSpec(set_point=0.4, half_life_min=120),
    "cortisol": HormoneSpec(set_point=0.3, half_life_min=360),
    "noradrenaline": HormoneSpec(set_point=0.3, half_life_min=5),
}


@dataclass(frozen=True)
class BodyParams:
    """体の層の性質一式。性格(Pack)と生活リズム(設定)を合わせたもの。"""

    specs: Mapping[str, HormoneSpec] = field(default_factory=lambda: dict(DEFAULT_SPECS))
    # 何もないときの PAD(性格の気質)。エヴァは「落ち着いて穏やか、控えめだが卑屈でない」
    temperament: tuple[float, float, float] = (0.2, -0.2, 0.1)
    # マスターの起床・就寝の目安(その日の 0 時からの分)。既定は 7:00 と 24:00
    wake_min: int = 7 * 60
    bed_min: int = 24 * 60
    # メラトニン:昼の値と、夜の山の高さ
    melatonin_base: float = 0.05
    melatonin_peak: float = 0.75
    # コルチゾールの朝の山(起きて30分後ごろ)の高さと幅(分)
    cortisol_morning: float = 0.12
    cortisol_morning_width_min: float = 60
    # 睡眠圧:夜(就寝〜起床)に会話がこの分数以上途切れたら、そこから先は「眠っていた」とみなす
    sleep_gap_min: float = 60
    # 起きている間に 1 へ近づく速さと、眠っている間に 0 へ戻る速さ(時定数。時間)
    sleep_rise_hours: float = 16
    sleep_fall_hours: float = 4
    # 長期の揺らぎ(アロスタシス、PR5)。基準点へのずれ。今は空
    drift: Mapping[str, float] = field(default_factory=dict)
    # 1日のリズムを測る時間帯。None ならこの PC の時間帯
    tz: tzinfo | None = None


@dataclass(frozen=True)
class Pulse:
    """出来事による一時的な上げ下げ。amount は効きやすさを掛けたあとの量(負なら下げる)。"""

    at: datetime
    hormone: str
    amount: float
    half_life_min: float
    source: str = ""
    id: str | None = None


@dataclass(frozen=True)
class SleepState:
    """睡眠圧の最後の記録。pressure は at の時点の値で、at は最後に会話した時刻。"""

    pressure: float
    at: datetime


@dataclass
class BodyState:
    """1キャラ分の体の状態(パルスの一覧と睡眠圧)。"""

    pulses: list[Pulse] = field(default_factory=list)
    sleep: SleepState | None = None


# --- 計算の部品 ---


def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    """x を lo〜hi に収める(感情の値の多くは 0〜1、PAD は -1〜1)。"""
    return max(lo, min(hi, x))


def decay(amount: float, half_life_min: float, elapsed_min: float) -> float:
    """半減期で薄れたあとの量。経過がマイナス(未来のパルス)ならまだ効かない。"""
    if elapsed_min < 0:
        return 0.0
    if half_life_min <= 0:
        return 0.0
    return float(amount * 0.5 ** (elapsed_min / half_life_min))


def _minutes(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds() / 60.0


def _local_minute(now: datetime, tz: tzinfo | None) -> float:
    """その日の 0 時からの分(この PC か、指定した時間帯で)。"""
    local = now.astimezone(tz) if tz else now.astimezone()
    return local.hour * 60 + local.minute + local.second / 60


def _circular(a: float, b: float) -> float:
    """1日(1440分)を輪として見た、時刻 a と b の近さ(分。0〜720)。"""
    d = abs(a - b) % 1440
    return min(d, 1440 - d)


def melatonin(now: datetime, p: BodyParams) -> float:
    """メラトニン:就寝の2時間前から上がり始め、眠りの真ん中で山になり、起床30分後に昼の値へ戻る。"""
    onset = (p.bed_min - 120) % 1440
    end = (p.wake_min + 30) % 1440
    length = (end - onset) % 1440 or 1440  # 夜の長さ(分)
    x = (_local_minute(now, p.tz) - onset) % 1440  # 夜が始まってからの分
    if x >= length:
        return p.melatonin_base
    # sin² で「なだらかに上がって、なだらかに下がる」山にする
    return clamp(p.melatonin_base + p.melatonin_peak * math.sin(math.pi * x / length) ** 2)


def cortisol_rhythm(now: datetime, p: BodyParams) -> float:
    """コルチゾールの朝の山(起きて30分後ごろ)。人の「起床時のコルチゾール反応」の例え。"""
    d = _circular(_local_minute(now, p.tz), p.wake_min + 30)
    w = p.cortisol_morning_width_min
    return p.cortisol_morning * math.exp(-(d * d) / (2 * w * w))


def in_night(now: datetime, p: BodyParams) -> bool:
    """マスターの就寝〜起床の時間帯か(この時間に会話が途切れたら、エヴァも眠る)。"""
    m = _local_minute(now, p.tz)
    bed, wake = p.bed_min % 1440, p.wake_min % 1440
    if bed <= wake:  # 例: 1:00〜7:00
        return bed <= m < wake
    return m >= bed or m < wake  # 例: 24:00(=0:00)以外で日をまたぐ 23:00〜7:00


# 睡眠圧の計算で、会話の空きを刻む幅(分)。小さいほど正確だが、何日も空くと計算が増える
_SLEEP_STEP_MIN = 10.0


def sleep_pressure_at(state: SleepState | None, now: datetime, p: BodyParams) -> float:
    """今の睡眠圧。人の眠りの「プロセスS」の簡易版。

    起きている間は 1 へ近づき、眠っている間は 0 へ戻る。

    最後の会話から今までの空きを刻んで、刻みごとに「起きていたか・眠っていたか」を決める。
    眠っていたとみなすのは「会話が sleep_gap_min 以上途切れていて、しかも夜(就寝〜起床)」の間だけ。
    昼に会話が空いても、エヴァは起きて待っている(睡眠圧はたまり続ける)。
    """
    if state is None:
        return 0.2  # まだ記録が無い(初めて起動した)。少し休んだあとくらいの値
    gap_min = max(0.0, _minutes(state.at, now))
    rise = p.sleep_rise_hours * 60
    fall = p.sleep_fall_hours * 60
    s = state.pressure
    done = 0.0
    while done < gap_min:
        step = min(_SLEEP_STEP_MIN, gap_min - done)
        mid = state.at + timedelta(minutes=done + step / 2)
        asleep = done + step / 2 >= p.sleep_gap_min and in_night(mid, p)
        if asleep:
            s *= math.exp(-step / fall)
        else:
            s = 1 - (1 - s) * math.exp(-step / rise)
        done += step
    return clamp(s)


def touch(state: BodyState, now: datetime, p: BodyParams) -> BodyState:
    """会話があった(起きている)ことを記録する。睡眠圧を今の値で確定させ、時刻を進める。"""
    pressure = sleep_pressure_at(state.sleep, now, p)
    return replace(state, sleep=SleepState(pressure=pressure, at=now))


def make_pulse(
    hormone: str,
    amount: float,
    now: datetime,
    p: BodyParams,
    *,
    source: str = "",
    half_life_min: float | None = None,
    id: str | None = None,
) -> Pulse:
    """パルスを作る。性格の効きやすさ(reactivity)はここで掛ける(保存する量は効いた量)。"""
    if hormone not in PULSED:
        raise ValueError(f"パルスで動かせないホルモンです: {hormone!r}(使えるもの: {PULSED})")
    spec = p.specs[hormone]
    return Pulse(
        at=now,
        hormone=hormone,
        amount=amount * spec.reactivity,
        half_life_min=half_life_min if half_life_min is not None else spec.half_life_min,
        source=source,
        id=id,
    )


def levels(state: BodyState, now: datetime, p: BodyParams) -> dict[str, float]:
    """今のホルモン7つの値(0〜1)。"""
    out: dict[str, float] = {}
    for name in PULSED:
        spec = p.specs[name]
        value = spec.set_point + p.drift.get(name, 0.0)
        value += sum(
            decay(x.amount, x.half_life_min, _minutes(x.at, now))
            for x in state.pulses
            if x.hormone == name
        )
        if name == "cortisol":
            value += cortisol_rhythm(now, p)
        out[name] = clamp(value)
    out["melatonin"] = melatonin(now, p)
    out["sleep_pressure"] = sleep_pressure_at(state.sleep, now, p)
    return out


def body_pad(lv: Mapping[str, float], p: BodyParams) -> tuple[float, float, float]:
    """体の層だけから見た PAD(快・覚醒・支配。−1〜+1)。

    基準点にいるときは性格の気質(temperament)そのもの。基準点からのずれで動かす。
    係数は「働きの例え」に沿った目安で、シミュレーターで見ながら調整する(MAINTENANCE.md)。
    """

    def dev(name: str) -> float:
        return lv[name] - (p.specs[name].set_point + p.drift.get(name, 0.0))

    mel = lv["melatonin"] - p.melatonin_base
    tired = max(0.0, lv["sleep_pressure"] - 0.5)  # 半分を超えた分だけ「疲れ」として効かせる
    pleasure = 0.5 * dev("dopamine") + 0.5 * dev("serotonin") + 0.3 * dev("oxytocin")
    pleasure -= 0.6 * dev("cortisol") + 0.2 * tired
    arousal = 0.8 * dev("noradrenaline") + 0.4 * dev("cortisol") + 0.3 * dev("dopamine")
    arousal -= 0.6 * mel + 0.5 * tired
    dominance = 0.5 * dev("serotonin") - 0.5 * dev("cortisol") + 0.2 * dev("dopamine")
    t = p.temperament
    return (
        clamp(t[0] + pleasure, -1, 1),
        clamp(t[1] + arousal, -1, 1),
        clamp(t[2] + dominance, -1, 1),
    )


def active_pulses(pulses: Iterable[Pulse], now: datetime, keep_hours: float = 48) -> list[Pulse]:
    """まだ効いているか、keep_hours 以内のパルスだけを残す(古いものは捨ててよい)。

    keep_hours 分は効き終わっても残す(気持ちタブで、その日の線を描くため)。
    """
    horizon = now - timedelta(hours=keep_hours)
    return [
        x
        for x in pulses
        if x.at >= horizon
        or abs(decay(x.amount, x.half_life_min, _minutes(x.at, now))) >= NEGLIGIBLE
    ]


# --- Pack の affect: 欄の読み込み ---


def params_from(
    affect: Mapping[str, Any] | None,
    rhythm: Mapping[str, Any] | None = None,
    tz: tzinfo | None = None,
) -> BodyParams:
    """Pack の affect: 欄と設定の affect.(生活リズム)から BodyParams を作る。

    affect: の書き方(どれも省略できる。省略したものは標準の値):
      set_points: {serotonin: 0.65, ...}   基準点
      half_lives: {cortisol: 300, ...}     半減期(分)
      reactivity: {cortisol: 0.6, ...}     効きやすさ(1 が標準)
      temperament: {P: 0.2, A: -0.2, D: 0.1}  何もないときの PAD
    不正な名前や値は ValueError(Pack の読み込みで「壊れた Pack」として扱う)。
    """
    affect = affect or {}
    rhythm = rhythm or {}
    for key in ("set_points", "half_lives", "reactivity"):
        unknown = set(affect.get(key) or {}) - set(PULSED)
        if unknown:
            raise ValueError(f"affect.{key} に知らないホルモンがあります: {sorted(unknown)}")
    specs: dict[str, HormoneSpec] = {}
    for name, base in DEFAULT_SPECS.items():
        sp = float((affect.get("set_points") or {}).get(name, base.set_point))
        hl = float((affect.get("half_lives") or {}).get(name, base.half_life_min))
        rc = float((affect.get("reactivity") or {}).get(name, base.reactivity))
        if not 0 <= sp <= 1 or hl <= 0 or rc < 0:
            raise ValueError(
                f"affect の {name} の値が範囲外です(基準点 0〜1、半減期 > 0、効き ≥ 0)"
            )
        specs[name] = HormoneSpec(set_point=sp, half_life_min=hl, reactivity=rc)
    temp = affect.get("temperament") or {}
    temperament = (
        float(temp.get("P", 0.2)),
        float(temp.get("A", -0.2)),
        float(temp.get("D", 0.1)),
    )
    if any(not -1 <= x <= 1 for x in temperament):
        raise ValueError("affect.temperament の P/A/D は −1〜1 で書いてください")
    return BodyParams(
        specs=specs,
        temperament=temperament,
        wake_min=parse_clock(str(rhythm.get("wake_time", "07:00"))),
        bed_min=parse_clock(str(rhythm.get("bed_time", "24:00"))),
        sleep_gap_min=float(rhythm.get("sleep_gap_minutes", 60)),
        sleep_rise_hours=float(rhythm.get("sleep_rise_hours", 16)),
        sleep_fall_hours=float(rhythm.get("sleep_fall_hours", 4)),
        tz=tz,
    )


def parse_clock(text: str) -> int:
    """ "07:00" や "24:00" を、その日の 0 時からの分にする("24:00" = 1440 = 翌 0 時)。"""
    try:
        h, m = text.strip().split(":")
        minutes = int(h) * 60 + int(m)
    except ValueError as e:
        raise ValueError(f"時刻は HH:MM で書いてください: {text!r}") from e
    if not 0 <= minutes <= 1440:
        raise ValueError(f"時刻は 00:00〜24:00 で書いてください: {text!r}")
    return minutes
