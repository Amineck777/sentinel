"""ベースモデルの比較(2026-12-12〜)に使うスクリプトの部品のテスト。

- scripts/make_model_variants.py: Modelfile の FROM だけ替える
- scripts/bench_chat.py の models: 測った値のまとめ方と、採用の目安の判定
Ollama には繋がない(文字列と数字の処理だけを確かめる)。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load(name: str) -> Any:
    """scripts/ のファイルをモジュールとして読む(scripts はパッケージではないため)。"""
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


MODELFILE = '''# エヴァ
FROM gemma4:e4b

PARAMETER temperature 0.7
PARAMETER num_ctx 8192
TEMPLATE """{{ .Prompt }}
"""
SYSTEM """あなたはエヴァです。
FROM という字が文中にあっても替えない。"""
MESSAGE user """おはよう"""
'''


def test_render_replaces_only_from_and_drops_template() -> None:
    mv = _load("make_model_variants")
    out = mv.render(MODELFILE, "gemma4:26b")
    assert "FROM gemma4:26b" in out
    assert "gemma4:e4b" not in out
    assert "TEMPLATE" not in out
    # 人格・お手本・設定はそのまま(行頭でない FROM の字も替えない)
    assert "FROM という字が文中にあっても替えない。" in out
    assert 'MESSAGE user """おはよう"""' in out
    assert "PARAMETER num_ctx 8192" in out


def test_render_refuses_lora_and_missing_from() -> None:
    mv = _load("make_model_variants")
    with pytest.raises(ValueError, match="LoRA"):
        mv.render(MODELFILE + "ADAPTER ./eva-lora.gguf\n", "qwen3.5:9b")
    with pytest.raises(ValueError, match="FROM"):
        mv.render('SYSTEM """x"""\n', "qwen3.5:9b")


def test_parse_variant() -> None:
    mv = _load("make_model_variants")
    assert mv.parse_variant("eva-26b=gemma4:26b") == ("eva-26b", "gemma4:26b")
    with pytest.raises(ValueError):
        mv.parse_variant("eva-26b")


def test_dry_run_writes_variant_files_and_keeps_original(tmp_path: Path, monkeypatch: Any) -> None:
    mv = _load("make_model_variants")
    src = tmp_path / "Modelfile"
    src.write_text(MODELFILE, encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["x", "--modelfile", str(src), "--dry-run"])
    assert mv.main() == 0
    assert src.read_text(encoding="utf-8") == MODELFILE  # 元は変わらない
    assert "FROM gemma4:26b" in (tmp_path / "Modelfile.eva-26b").read_text(encoding="utf-8")
    assert "FROM qwen3.5:9b" in (tmp_path / "Modelfile.eva-q9").read_text(encoding="utf-8")


def _run(first: int, tps: float, prompt: int = 300, load: int = 0) -> dict[str, Any]:
    return {
        "first_ms": first,
        "tok_per_s": tps,
        "prompt_ms": prompt,
        "prompt_tokens": 900,
        "load_ms": load,
    }


def test_summarize_takes_median_and_placement() -> None:
    bc = _load("bench_chat")
    row = bc.summarize_model(
        "eva-26b",
        _run(25000, 12.0, load=20000),
        [_run(1800, 14.0), _run(2200, 12.0), _run(9000, 13.0)],
        {"name": "eva-26b:latest", "size": 18_000_000_000, "size_vram": 6_000_000_000},
        {"ram_used_gb": 24.04, "ram_total_gb": 34.0, "swap_gb": 0.0},
    )
    assert row["warm_first_ms"] == 2200  # 中央値(1回だけの遅れに引っ張られない)
    assert row["tok_per_s"] == 13.0
    assert row["load_ms"] == 20000
    assert (row["vram_gb"], row["ram_gb"], row["gpu_pct"]) == (6.0, 12.0, 33)
    assert row["ram_used_gb"] == 24.0


def test_check_bars_against_baseline() -> None:
    bc = _load("bench_chat")
    base = {"warm_first_ms": 800, "tok_per_s": 40, "load_ms": 5000, "ram_used_gb": 14}
    ok = {"warm_first_ms": 1500, "tok_per_s": 12, "load_ms": 20000, "ram_used_gb": 25}
    assert all(bc.check_bars(ok, base).values())
    # 2.5 秒以内でも、1台目の2倍を超えたら × にする
    slow = dict(ok, warm_first_ms=2000)
    assert bc.check_bars(slow, base)["warm"] is False
    # 書く速さが足りない・測れなかった項目
    bars = bc.check_bars(dict(ok, tok_per_s=8, ram_used_gb=None), base)
    assert bars["tps"] is False and bars["ram"] is None


def test_render_models_marks_stop() -> None:
    bc = _load("bench_chat")
    rows = [
        bc.summarize_model(
            "eva",
            _run(3000, 40.0, load=4000),
            [_run(700, 40.0)] * 3,
            {"name": "eva", "size": 8, "size_vram": 8},
            None,
        ),
        bc.summarize_model(
            "eva-26b",
            _run(40000, 7.0, load=35000),
            [_run(3000, 7.0)] * 3,
            {"name": "eva-26b", "size": 18, "size_vram": 6},
            None,
        ),
    ]
    text = bc.render_models(rows)
    assert "| eva | ○ | ○ | ○ | - | 進める |" in text
    assert "| eva-26b | × | × | × | - | 止める |" in text
