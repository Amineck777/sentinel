"""秘密の値(API キーなど)の保存先(ADR 0119)。

平文の config.yaml には置かず、OS の資格情報の保存先に入れる(keyring ライブラリ)。
Windows では「資格情報マネージャー」、macOS ではキーチェーンになる。
保存先が使えない環境(CI の Linux など)では、読むと None・書くと SecretStoreError。
"""

from __future__ import annotations

import contextlib
import logging

log = logging.getLogger("sentinel.secrets")

SERVICE = "sentinel"  # 資格情報マネージャーに出る名前


class SecretStoreError(Exception):
    """保存先が使えない・書けなかった。文はそのまま画面に見せる。"""


def get_secret(name: str) -> str | None:
    try:
        import keyring

        value = keyring.get_password(SERVICE, name)
    except Exception as e:  # 保存先が無い・壊れている。キーが無いのと同じに扱う
        log.info("秘密の値 %s を読めませんでした: %s", name, type(e).__name__)
        return None
    return value or None


def set_secret(name: str, value: str | None) -> None:
    """value が None か空なら消す。"""
    try:
        import keyring

        if value:
            keyring.set_password(SERVICE, name, value)
        else:
            # もともと無いときの「消せません」は気にしない
            with contextlib.suppress(keyring.errors.PasswordDeleteError):
                keyring.delete_password(SERVICE, name)
    except Exception as e:
        raise SecretStoreError(
            f"この PC では安全な保存先(資格情報マネージャー)が使えませんでした: {type(e).__name__}"
        ) from e
