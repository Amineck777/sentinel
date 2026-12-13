"""scripts/start_dev.py(ワンクリック開発起動)の、依存を入れ直すかどうかの判定。"""

from __future__ import annotations

import importlib.util
import socket
from pathlib import Path
from types import ModuleType

REPO = Path(__file__).resolve().parents[2]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("start_dev", REPO / "scripts" / "start_dev.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sd = _load()


def test_初回は入れ直しが要る(tmp_path: Path) -> None:
    deps = tmp_path / "pyproject.toml"
    deps.write_text("a", encoding="utf-8")
    assert sd.needs_install([deps], tmp_path / "stamp")


def test_同じ中身なら入れ直さない_変われば入れ直す(tmp_path: Path) -> None:
    deps = tmp_path / "package.json"
    lock = tmp_path / "package-lock.json"
    deps.write_text("a", encoding="utf-8")
    lock.write_text("1", encoding="utf-8")
    stamp = tmp_path / "node_modules" / ".sentinel-deps"
    sd.write_stamp([deps, lock], stamp)
    assert not sd.needs_install([deps, lock], stamp)
    lock.write_text("2", encoding="utf-8")
    assert sd.needs_install([deps, lock], stamp)


def test_ファイルが無いことも指紋に入る(tmp_path: Path) -> None:
    deps = tmp_path / "package.json"
    lock = tmp_path / "package-lock.json"
    deps.write_text("a", encoding="utf-8")
    before = sd.fingerprint([deps, lock])
    lock.write_text("", encoding="utf-8")
    assert sd.fingerprint([deps, lock]) != before


def test_ポートが開いているかを見る() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        assert sd.port_open(port)
    assert not sd.port_open(port)


def test_OLLAMA_HOSTのポートを読む() -> None:
    assert sd.ollama_port({}) == 11434
    assert sd.ollama_port({"OLLAMA_HOST": "127.0.0.1:11500"}) == 11500
    assert sd.ollama_port({"OLLAMA_HOST": "http://0.0.0.0:11600/"}) == 11600
    assert sd.ollama_port({"OLLAMA_HOST": "0.0.0.0"}) == 11434
