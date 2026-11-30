"""疑似感情の係(ADR 0118)。体の層の保存と読み出しを1か所に集める。

計算は body.py(DB に触らない)に任せ、ここは「DB から状態を読む → 計算 → 保存」だけを行う。
記憶のグラフの係(memory/graph/)と同じく、疑似感情の表(affect_*)に書くのはこのクラスだけにする。

- on_activity: 発言を見ずに「起きている」ことだけ記録する(on_turn と同じ)
- on_turn:     マスターの発言(と時刻)から気持ちを生み、ホルモンを出す。睡眠圧も確定させる
- on_reply:    エヴァが返答に書いた感情タグを、弱い気持ちとして残す
- inner_state: 内面メモ(プロンプトに入れる文)と、観測ログ用の要約
- pulse:       ホルモンを手で上げ下げする(確認用 API から)
- snapshot:    今の体の状態と気持ちを返す。読むときに経過時間から計算する
- history / undo / redo / reset: 記憶の窓の「気持ち」タブ(PR6)。線・履歴・判定の取り消し・初期化

キャラごとに状態を持つ。汎用モード(キャラなし)では何もしない(ADR 0118 §1)。

ファイルの分け方(外からは今までどおり `from sentinel_core.emotion.engine import AffectEngine`):
- base.py: 時刻の形、接続、キャラごとの体の設定(EngineBase)、params_resolver
- state.py: 状態の読み書き(StateStore。EngineBase の子)
- events.py / views.py / tab.py: AffectEngine の一部(Mixin。StateStore の子)。
  この __init__.py で1つのクラスにまとめる
"""

from __future__ import annotations

from sentinel_core.emotion.engine.base import from_iso, params_resolver, to_iso, utcnow
from sentinel_core.emotion.engine.events import EventsMixin
from sentinel_core.emotion.engine.tab import TabMixin
from sentinel_core.emotion.engine.views import MODE_OF, ViewsMixin

__all__ = [
    "MODE_OF",
    "AffectEngine",
    "from_iso",
    "params_resolver",
    "to_iso",
    "utcnow",
]


class AffectEngine(EventsMixin, ViewsMixin, TabMixin):
    """疑似感情の係。中身は Mixin ごとのファイルにある(このファイルの説明を参照)。"""
