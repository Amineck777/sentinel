"""歯車 → 声で話す の値(ADR 0125 PR4)。

毎日触るもの(オン・オフ、使うマイク、送る前に確かめる)だけをここに置く。
しきい値などの調整値は config.yaml の stt:(MAINTENANCE.md「声で話す」。決まり M5)。
保存先は DB の kv(声かけの歯車と同じ仕組み)に「stt.<名前>」で1つずつ。
"""

from __future__ import annotations

from typing import Any, Protocol

_PREFIX = "stt."


class KV(Protocol):
    def get_state(self, key: str) -> str | None: ...

    def set_state(self, key: str, value: str) -> None: ...


class VoicePrefs:
    def __init__(self, kv: KV, cfg: dict[str, Any]) -> None:
        self._kv = kv
        self._cfg = cfg  # config.yaml の stt:(マイクの初期値に使う)

    def _get(self, name: str) -> str | None:
        return self._kv.get_state(_PREFIX + name)

    def enabled(self) -> bool:
        """声で話すを使うか(初期はオン。モデルが無ければ聞き始めで分かりやすく断る)"""
        return self._get("enabled") != "0"

    def confirm(self) -> bool:
        """聞き取った文をすぐ送らず、入力欄に入れて確かめてから送るか(初期はオフ = すぐ送る)"""
        return self._get("confirm") == "1"

    def conversation(self) -> bool:
        """会話モード: 声で話しかけた返事をエヴァが言い終えたら、続けてもう一度聞く(初期はオフ)。

        聞き始めは画面が決める(声の再生が終わった時刻を知っているのは画面だけ)。
        話さなければ no_speech_timeout_s(8秒)で黙って取りやめる。
        """
        return self._get("conversation") == "1"

    def mic_device(self) -> int | str | None:
        """使うマイク。歯車で選んでいなければ config の stt.mic_device(null = Windows の既定)。

        歯車で選んだ番号は数字の文字列で保存する。"default" は「Windows の既定」を選んだ印。
        """
        v = self._get("mic_device")
        if v is None or v == "":
            dev = self._cfg.get("mic_device")
            return dev if isinstance(dev, (int, str)) else None
        if v == "default":
            return None
        return int(v) if v.isdigit() else v

    def to_json(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled(),
            "confirm": self.confirm(),
            "conversation": self.conversation(),
            "mic_device": self.mic_device(),
        }

    def update(self, patch: dict[str, Any]) -> None:
        """画面から来た変更を確かめて保存する。おかしな値は ValueError(何も保存しない)。"""
        writes: dict[str, str] = {}
        for name, value in patch.items():
            if name in ("enabled", "confirm", "conversation"):
                writes[name] = "1" if bool(value) else "0"
            elif name == "mic_device":
                # null = Windows の既定。番号(0 以上)か、マイクの名前の一部
                if value is None:
                    writes[name] = "default"
                elif isinstance(value, bool):
                    raise ValueError("mic_device は番号か名前です")
                elif isinstance(value, int):
                    if value < 0:
                        raise ValueError("mic_device の番号は 0 以上です")
                    writes[name] = str(value)
                elif isinstance(value, str) and value.strip():
                    writes[name] = value.strip()
                else:
                    raise ValueError("mic_device は番号か名前です")
            else:
                raise ValueError(f"知らない設定です: {name!r}")
        for name, text in writes.items():
            self._kv.set_state(_PREFIX + name, text)
