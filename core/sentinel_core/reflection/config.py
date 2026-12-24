"""夜の振り返りの調整値と、歯車で変える設定(ADR 0129)。

- ReflectionConfig: config.yaml の reflection:(MAINTENANCE.md「夜の振り返り」に意味を書く。
  ふだんは触らない)
- ReflectionSettings: 歯車 → エヴァの行動 →「夜の振り返り」で変える値。DB の kv に保存する
  (声かけ・検索の設定と同じ置き方)
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class ReflectionConfig:
    check_seconds: float = 60  # 始めてよいかを見る間隔。0 で係を動かさない
    idle_minutes: float = 30  # 就寝時刻のあと、これだけ静かなら始める
    catchup_idle_minutes: float = 20  # 夜に動けなかった翌日、これだけ空いたら前の日の分を行う
    startup_grace_minutes: float = 5  # 起動してからこの分数は始めない
    day_boundary_hour: int = 5  # 「その日」の区切り(朝5時)
    max_minutes: float = 40  # 1晩にかける時間の上限
    memory_minutes: float = 15  # そのうち記憶の片付け(関係の推測と整理係)にかける上限
    lookback_hours: float = 36  # ぶれ・候補・振り返りで読む発言の範囲
    llm_timeout_sec: float = 120  # LLM 呼び出し1回を待つ最長の秒数
    judge_samples: int = 20  # 審査役に見せる返事の数の上限
    judge_low_score: int = 2  # 審査がこの点以下なら「人格から外れた」
    probe_cases: int = 12  # 小テストのケースの数
    drift_rule_rate: float = 0.05  # 機械の判定の違反の割合の目安
    drift_probe_drop: float = 10  # 小テストの合格率の下がり幅の目安(点)
    drift_judge_count: int = 3  # 審査の「外れた」の件数の目安
    note_max_lines: int = 3  # 申し送りの行数の上限
    note_max_tokens: int = 120  # 申し送りの合計トークンの上限
    note_days: float = 3  # 申し送りの期限(日)
    proposal_after_renewals: int = 2  # この回数延ばしたら手直しの提案
    proposal_after_days: float = 7  # この日数続いたら手直しの提案
    lora_good_max: int = 5  # 1晩のよい返事の候補の上限
    lora_rewrite_max: int = 5  # 1晩の書き直しの候補の上限
    lora_context_turns: int = 2  # 候補に入れる前の会話の往復の数
    lora_good_min_score: int = 4  # よい返事に選ぶ審査の点の下限
    diary_max_chars: int = 200  # 今日の振り返りの長さの上限

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ReflectionConfig:
        # 知らない鍵は無視し、型だけそろえる(書き間違いで起動を止めない。声かけと同じ)
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        base = cls()
        return cls(**{k: type(getattr(base, k))(v) for k, v in known.items()})


class KV(Protocol):
    def get_state(self, key: str) -> str | None: ...

    def set_state(self, key: str, value: str) -> None: ...


# 歯車で変える設定の初期値(設計書「画面・設定・記録」。2026-12-21 悠斗が推奨どおりに決定)
SETTING_DEFAULTS: dict[str, Any] = {
    "enabled": True,  # 夜の振り返りを使う
    "notes": True,  # 申し送りを自動で使う
    "lora": True,  # 学習データの候補を集める
    "export_dir": "",  # 学習データの書き出し先。空なら {データフォルダ}/training
}
_PREFIX = "reflection."
_BOOLS = ("enabled", "notes", "lora")


class ReflectionSettings:
    """歯車の「夜の振り返り」の値。kv に「reflection.<名前>」で1つずつ保存する。"""

    def __init__(self, kv: KV, data_dir: Path) -> None:
        self._kv = kv
        # 書き出し先の初期値を決めるためのデータフォルダ({APP_DATA}/sentinel)
        self._data_dir = data_dir

    def _flag(self, name: str) -> bool:
        # 保存されていなければ初期値(どれもオン)。"0" のときだけオフ
        return self._kv.get_state(_PREFIX + name) != "0"

    def enabled(self) -> bool:
        return self._flag("enabled")

    def notes_enabled(self) -> bool:
        return self._flag("notes")

    def lora_enabled(self) -> bool:
        return self._flag("lora")

    def export_dir(self) -> Path:
        """学習データの書き出し先。歯車で選んでいなければデータフォルダの training\\。

        公開リポジトリの外に置く(実際の会話が入るため。ADR 0129 の決まり)。
        """
        chosen = (self._kv.get_state(_PREFIX + "export_dir") or "").strip()
        return Path(chosen) if chosen else self._data_dir / "training"

    def to_json(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled(),
            "notes": self.notes_enabled(),
            "lora": self.lora_enabled(),
            "export_dir": str(self.export_dir()),
            "export_dir_default": str(self._data_dir / "training"),
        }

    def update(self, patch: dict[str, Any]) -> None:
        """画面から来た変更を確かめて保存する。おかしな値は ValueError(何も保存しない)。"""
        writes: dict[str, str] = {}
        for name, value in patch.items():
            if name in _BOOLS:
                writes[name] = "1" if bool(value) else "0"
            elif name == "export_dir":
                text = str(value or "").strip()
                if text and not Path(text).is_absolute():
                    raise ValueError("書き出し先はフルパス(C:\\... など)で指定してください")
                writes[name] = text
            else:
                raise ValueError(f"知らない設定です: {name!r}")
        for name, text in writes.items():
            self._kv.set_state(_PREFIX + name, text)
