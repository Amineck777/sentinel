"""設計の健康診断の計測係(Architecture Monitor)。docs/health/README.md を参照。

コードベースの構造を、LLM の推測ではなく決まった計算で測り、JSON に残す。
同じ計算を毎回使うので、前回の診断と数字で比べられる(診断の履歴)。

測るもの:
- ファイルの大きさ(空行を除いた行数)。Python / TypeScript / Rust / CSS
- Python の関数・メソッドの長さと循環的複雑度(McCabe の近似。分岐の数 + 1)
- Python のクラスの大きさ(メソッド数・行数)
- 依存関係: Python(sentinel_core の中)と TypeScript(app/src の中)の import のグラフ、
  循環依存(強連結成分)、出ていく数(fan-out)・入ってくる数(fan-in)
- 重複: 空行とコメントを除いた連続8行が、別の場所にそのまま現れる箇所(簡易のコピペ検出)
- テスト: テストファイル・テスト関数の数(Python / フロント)

使い方(リポジトリ直下で。Windows は1行ずつ):
    core\\.venv\\Scripts\\python.exe scripts\\arch_health.py
    core\\.venv\\Scripts\\python.exe scripts\\arch_health.py --save

- 何も付けないと、結果の要約を画面に出すだけ(ファイルは書かない)
- --save で docs/health/metrics/<日付>.json に保存し、直前の保存と比べた差を出す
- 標準ライブラリだけで動く(追加のインストールは要らない)。
  radon・jscpd などの専用ツールより粗いが、どの PC でも同じ数字になることを優先した
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import subprocess
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
METRICS_DIR = ROOT / "docs" / "health" / "metrics"

# 計測の版。計算の仕方を変えたら上げる(版が違う記録どうしは、差を参考程度に見る)
METRICS_VERSION = 1

# 「大きすぎる」の目安。超えたものを一覧に出す(良し悪しの判定ではなく、見直す候補)
FILE_LINES_WARN = 600  # 1ファイルの行数(空行を除く)
FUNC_LINES_WARN = 80  # 1つの関数の行数
FUNC_CC_WARN = 15  # 1つの関数の複雑度(radon の C 評価の上の方)
CLASS_METHODS_WARN = 25  # 1つのクラスのメソッド数

# 重複とみなす連続行数
DUP_WINDOW = 8

# 測る場所。生成物・依存物・テスト用データは見ない
SOURCES = {
    "python": [ROOT / "core" / "sentinel_core"],
    "python_tests": [ROOT / "core" / "tests"],
    "ts": [ROOT / "app" / "src"],
    "rust": [ROOT / "app" / "src-tauri" / "src"],
    "scripts": [ROOT / "scripts"],
}
SKIP_DIRS = {"__pycache__", "node_modules", "dist", "target", ".venv"}


# ---------------------------------------------------------------- ファイル集め


def files_under(roots: list[Path], suffixes: tuple[str, ...]) -> list[Path]:
    """roots の下から、指定の拡張子のファイルを並べて返す(SKIP_DIRS は入らない)。"""
    out: list[Path] = []
    for root in roots:
        if not root.exists():
            continue
        for p in sorted(root.rglob("*")):
            if p.is_file() and p.suffix in suffixes and not (set(p.parts) & SKIP_DIRS):
                out.append(p)
    return out


def rel(p: Path) -> str:
    """表示用に、リポジトリ直下からの相対パス(区切りは / にそろえる)。"""
    return p.relative_to(ROOT).as_posix()


def code_lines(text: str) -> int:
    """空行を除いた行数。コメント行は数える(このリポジトリはコメントも設計の一部のため)。"""
    return sum(1 for line in text.splitlines() if line.strip())


# ---------------------------------------------------------------- Python の計測


class _Complexity(ast.NodeVisitor):
    """関数1つの循環的複雑度(分岐の数 + 1)を数える。

    数えるもの: if / for / while / except / with の無い分岐、三項演算子、
    and・or(1つ増えるごとに +1)、内包表記の if、match の case、assert。
    入れ子の関数は別に数えるので、中には入らない。
    """

    def __init__(self) -> None:
        self.count = 1

    def generic_visit(self, node: ast.AST) -> None:
        branches = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.Assert)
        if isinstance(node, (*branches, ast.ExceptHandler)):
            self.count += 1
        elif isinstance(node, ast.BoolOp):
            self.count += len(node.values) - 1
        elif isinstance(node, ast.comprehension):
            self.count += len(node.ifs)
        elif isinstance(node, ast.match_case):
            self.count += 1
        super().generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:  # noqa: N802
        return  # 入れ子の関数は数えない(外側で別に測る)

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]  # noqa: N815
    visit_Lambda = visit_FunctionDef  # type: ignore[assignment]  # noqa: N815


def complexity(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    """関数の本体だけを見て複雑度を返す。"""
    v = _Complexity()
    for stmt in fn.body:
        v.visit(stmt)
    return v.count


def module_name(path: Path) -> str:
    """core/sentinel_core/memory/graph.py → sentinel_core.memory.graph"""
    parts = list(path.relative_to(ROOT / "core").with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def python_metrics() -> dict[str, Any]:
    """Python コア(core/sentinel_core)の大きさ・複雑度・依存を測る。"""
    files = files_under(SOURCES["python"], (".py",))
    modules = {module_name(p) for p in files}
    file_rows: list[dict[str, Any]] = []
    funcs: list[dict[str, Any]] = []
    classes: list[dict[str, Any]] = []
    imports: dict[str, set[str]] = defaultdict(set)

    for p in files:
        text = p.read_text(encoding="utf-8")
        tree = ast.parse(text)
        mod = module_name(p)
        file_rows.append({"path": rel(p), "lines": code_lines(text)})

        # 関数とメソッド(クラスの中も、入れ子も全部)
        def walk(node: ast.AST, prefix: str, p: Path = p) -> None:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    name = f"{prefix}{child.name}"
                    funcs.append(
                        {
                            "path": rel(p),
                            "name": name,
                            "line": child.lineno,
                            "lines": (child.end_lineno or child.lineno) - child.lineno + 1,
                            "cc": complexity(child),
                        }
                    )
                    walk(child, f"{name}.")
                elif isinstance(child, ast.ClassDef):
                    methods = [
                        m
                        for m in child.body
                        if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                    ]
                    classes.append(
                        {
                            "path": rel(p),
                            "name": child.name,
                            "line": child.lineno,
                            "lines": (child.end_lineno or child.lineno) - child.lineno + 1,
                            "methods": len(methods),
                            "public_methods": sum(not m.name.startswith("_") for m in methods),
                        }
                    )
                    walk(child, f"{prefix}{child.name}.")
                else:
                    walk(child, prefix)

        walk(tree, "")

        # import(関数の中の import も含む。遅延 import も依存には違いないため)
        for node in ast.walk(tree):
            targets: list[str] = []
            if isinstance(node, ast.Import):
                targets = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                base = node.module
                if node.level:  # 相対 import を絶対名へ
                    pkg = mod.split(".")
                    if p.name != "__init__.py":
                        pkg = pkg[:-1]
                    pkg = pkg[: len(pkg) - (node.level - 1)]
                    base = ".".join([*pkg, node.module])
                targets = [base] + [f"{base}.{a.name}" for a in node.names]
            for t in targets:
                # いちばん長く一致する、自分たちのモジュールにつなぐ
                while t and t not in modules:
                    t = t.rpartition(".")[0]
                if t and t != mod and t.startswith("sentinel_core."):
                    imports[mod].add(t)

    graph = {m: sorted(imports.get(m, set())) for m in sorted(modules)}
    return {
        "files": sorted(file_rows, key=lambda r: -r["lines"]),
        "total_lines": sum(r["lines"] for r in file_rows),
        "functions": funcs,
        "classes": classes,
        "graph": graph,
    }


# ---------------------------------------------------------------- TypeScript の計測

_TS_IMPORT = re.compile(r"""(?:import|export)\s[^;]*?from\s+["'](\.{1,2}/[^"']+)["']""", re.S)


def ts_metrics() -> dict[str, Any]:
    """フロント(app/src)の大きさと、相対 import のグラフを測る。"""
    files = files_under(SOURCES["ts"], (".ts", ".tsx"))
    known = {p.with_suffix("") for p in files}
    file_rows: list[dict[str, Any]] = []
    graph: dict[str, list[str]] = {}
    for p in files:
        text = p.read_text(encoding="utf-8")
        file_rows.append({"path": rel(p), "lines": code_lines(text)})
        deps: set[str] = set()
        for spec in _TS_IMPORT.findall(text):
            target = (p.parent / spec).resolve()
            target = target.with_suffix("") if target.suffix in (".ts", ".tsx") else target
            if target in known:
                deps.add(rel(target))
            elif (target / "index") in known:
                deps.add(rel(target / "index"))
        graph[rel(p.with_suffix(""))] = sorted(deps)
    css = files_under(SOURCES["ts"], (".css",))
    return {
        "files": sorted(file_rows, key=lambda r: -r["lines"]),
        "total_lines": sum(r["lines"] for r in file_rows),
        "css_files": sorted(
            ({"path": rel(p), "lines": code_lines(p.read_text(encoding="utf-8"))} for p in css),
            key=lambda r: -r["lines"],
        ),
        "graph": graph,
    }


def rust_metrics() -> dict[str, Any]:
    """Tauri のシェル(app/src-tauri/src)の大きさ。"""
    rows = [
        {"path": rel(p), "lines": code_lines(p.read_text(encoding="utf-8"))}
        for p in files_under(SOURCES["rust"], (".rs",))
    ]
    return {
        "files": sorted(rows, key=lambda r: -r["lines"]),
        "total_lines": sum(r["lines"] for r in rows),
    }


# ---------------------------------------------------------------- 依存のグラフの分析


def cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    """強連結成分(Tarjan 法)のうち、2つ以上が互いに依存し合っているものを返す。"""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    out: list[list[str]] = []
    counter = [0]

    def visit(v: str) -> None:
        # 再帰は浅い(モジュール数が数百程度)ので、素直に再帰で書く
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on_stack.add(v)
        for w in graph.get(v, []):
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                out.append(sorted(comp))

    for v in sorted(graph):
        if v not in index:
            visit(v)
    return sorted(out)


def package_graph(graph: dict[str, list[str]], depth: int) -> dict[str, list[str]]:
    """モジュールのグラフを、パッケージ(名前の先頭 depth 個)単位にまとめる。"""

    def pkg(m: str) -> str:
        return ".".join(m.split(".")[:depth])

    out: dict[str, set[str]] = defaultdict(set)
    for a, deps in graph.items():
        out[pkg(a)]
        for b in deps:
            if pkg(a) != pkg(b):
                out[pkg(a)].add(pkg(b))
    return {k: sorted(v) for k, v in sorted(out.items())}


def fan(graph: dict[str, list[str]]) -> dict[str, dict[str, int]]:
    """各ノードの fan-out(依存している数)と fan-in(依存されている数)。"""
    fan_in: dict[str, int] = defaultdict(int)
    for deps in graph.values():
        for d in deps:
            fan_in[d] += 1
    return {n: {"out": len(graph[n]), "in": fan_in.get(n, 0)} for n in graph}


# ---------------------------------------------------------------- 重複の検出

_COMMENT = re.compile(r"^\s*(#|//|/\*|\*|\*/)")


def duplicates() -> dict[str, Any]:
    """空行・コメント・import を除いた連続 DUP_WINDOW 行が、別の場所に同じ形で現れる所を探す。

    行の前後の空白は無視する(字下げが違っても同じとみなす)。
    重なり合う窓は1つの「かたまり」にまとめて数える。
    """
    files = (
        files_under(SOURCES["python"], (".py",))
        + files_under(SOURCES["ts"], (".ts", ".tsx", ".css"))
        + files_under(SOURCES["rust"], (".rs",))
    )
    seen: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for p in files:
        lines: list[tuple[int, str]] = []
        for no, raw in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            s = raw.strip()
            if not s or _COMMENT.match(s) or s.startswith(("import ", "from ")):
                continue
            if len(s) <= 3:  # 閉じかっこだけの行などは数えない(どこにでもあるため)
                continue
            lines.append((no, s))
        for i in range(len(lines) - DUP_WINDOW + 1):
            chunk = "\n".join(s for _, s in lines[i : i + DUP_WINDOW])
            h = hashlib.sha1(chunk.encode("utf-8")).hexdigest()
            seen[h].append((rel(p), lines[i][0]))

    # 2か所以上に現れた窓だけ。同じファイルの連続する窓は1つのかたまりにまとめる
    blocks: dict[tuple[str, str], list[int]] = defaultdict(list)
    for places in seen.values():
        if len(places) < 2:
            continue
        files_here = sorted({f for f, _ in places})
        key = (files_here[0], files_here[-1])
        blocks[key].extend(line for _, line in places)
    groups = []
    for (a, b), starts in sorted(blocks.items()):
        groups.append({"files": [a, b] if a != b else [a], "windows": len(starts)})
    return {
        "window": DUP_WINDOW,
        "groups": groups,
        "dup_windows": sum(g["windows"] for g in groups),
    }


# ---------------------------------------------------------------- テスト


def test_metrics() -> dict[str, Any]:
    """テストファイルとテスト関数の数(Python と フロント)。"""
    py_files = [
        p for p in files_under(SOURCES["python_tests"], (".py",)) if p.name.startswith("test_")
    ]
    py_tests = 0
    for p in py_files:
        tree = ast.parse(p.read_text(encoding="utf-8"))
        py_tests += sum(
            isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")
            for n in ast.walk(tree)
        )
    ts_files = [
        p
        for p in files_under([ROOT / "app" / "src"], (".ts", ".tsx"))
        if re.search(r"\.(test|spec)\.tsx?$", p.name)
    ]
    return {
        "python_test_files": len(py_files),
        "python_tests": py_tests,
        "frontend_test_files": len(ts_files),
    }


# ---------------------------------------------------------------- まとめと比較


def git_commit() -> str:
    """今の HEAD のコミット(短い形)。git が無ければ空。"""
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def collect() -> dict[str, Any]:
    """全部を測って1つの辞書にする(JSON に保存する形)。"""
    py = python_metrics()
    ts = ts_metrics()
    rs = rust_metrics()
    py_pkg = package_graph(py["graph"], 2)
    big_funcs = [
        f for f in py["functions"] if f["lines"] > FUNC_LINES_WARN or f["cc"] > FUNC_CC_WARN
    ]
    big_classes = [c for c in py["classes"] if c["methods"] > CLASS_METHODS_WARN]
    big_files = [
        r
        for r in py["files"] + ts["files"] + ts["css_files"] + rs["files"]
        if r["lines"] > FILE_LINES_WARN
    ]
    ccs = [f["cc"] for f in py["functions"]]
    py_fan = fan(py["graph"])
    ts_fan = fan(ts["graph"])
    return {
        "metrics_version": METRICS_VERSION,
        "date": date.today().isoformat(),
        "commit": git_commit(),
        "thresholds": {
            "file_lines": FILE_LINES_WARN,
            "func_lines": FUNC_LINES_WARN,
            "func_cc": FUNC_CC_WARN,
            "class_methods": CLASS_METHODS_WARN,
        },
        "size": {
            "python_lines": py["total_lines"],
            "python_files": len(py["files"]),
            "ts_lines": ts["total_lines"],
            "ts_files": len(ts["files"]),
            "css_lines": sum(r["lines"] for r in ts["css_files"]),
            "rust_lines": rs["total_lines"],
        },
        "python": {
            "functions": len(py["functions"]),
            "cc_avg": round(sum(ccs) / len(ccs), 2) if ccs else 0,
            "cc_max": max(ccs) if ccs else 0,
            "large_functions": sorted(big_funcs, key=lambda f: (-f["cc"], -f["lines"])),
            "large_classes": sorted(big_classes, key=lambda c: -c["methods"]),
            "module_cycles": cycles(py["graph"]),
            "package_cycles": cycles(py_pkg),
            "package_graph": py_pkg,
            "top_fan_out": sorted(
                ({"module": m, **v} for m, v in py_fan.items()), key=lambda r: -r["out"]
            )[:8],
            "top_fan_in": sorted(
                ({"module": m, **v} for m, v in py_fan.items()), key=lambda r: -r["in"]
            )[:8],
        },
        "ts": {
            "module_cycles": cycles(ts["graph"]),
            "top_fan_out": sorted(
                ({"module": m, **v} for m, v in ts_fan.items()), key=lambda r: -r["out"]
            )[:8],
        },
        "large_files": sorted(big_files, key=lambda r: -r["lines"]),
        "duplication": duplicates(),
        "tests": test_metrics(),
    }


def headline(m: dict[str, Any]) -> dict[str, float]:
    """前回と比べる数字(増えたか減ったかを見るもの)。"""
    return {
        "Python 行数": m["size"]["python_lines"],
        "TS 行数": m["size"]["ts_lines"],
        "CSS 行数": m["size"]["css_lines"],
        "Rust 行数": m["size"]["rust_lines"],
        "Python 複雑度の平均": m["python"]["cc_avg"],
        "Python 複雑度の最大": m["python"]["cc_max"],
        "大きすぎる関数": len(m["python"]["large_functions"]),
        "大きすぎるクラス": len(m["python"]["large_classes"]),
        "大きすぎるファイル": len(m["large_files"]),
        "Python 循環依存(モジュール)": len(m["python"]["module_cycles"]),
        "TS 循環依存": len(m["ts"]["module_cycles"]),
        "重複の窓": m["duplication"]["dup_windows"],
        "Python テスト数": m["tests"]["python_tests"],
        "フロントのテストファイル": m["tests"]["frontend_test_files"],
    }


def previous() -> dict[str, Any] | None:
    """docs/health/metrics/ にある、今日より前のいちばん新しい記録。"""
    today = date.today().isoformat()
    olds = sorted(p for p in METRICS_DIR.glob("*.json") if p.stem < today)
    return json.loads(olds[-1].read_text(encoding="utf-8")) if olds else None


def summary(m: dict[str, Any], prev: dict[str, Any] | None) -> str:
    """画面に出す要約(Markdown の表)。前回があれば差も並べる。"""
    out = [f"# 計測 {m['date']}(commit {m['commit'] or '不明'})", ""]
    now = headline(m)
    old = headline(prev) if prev else {}
    out.append(f"| 項目 | 今回 | 前回({prev['date'] if prev else 'なし'}) | 差 |")
    out.append("|---|---|---|---|")
    for k, v in now.items():
        o = old.get(k)
        diff = "" if o is None else f"{v - o:+g}"
        out.append(f"| {k} | {v:g} | {'' if o is None else f'{o:g}'} | {diff} |")
    out += ["", "## 大きすぎる関数(Python。複雑度の高い順)", ""]
    for f in m["python"]["large_functions"][:20]:
        out.append(f"- `{f['path']}:{f['line']}` {f['name']} 複雑度 {f['cc']} / {f['lines']} 行")
    out += ["", "## 大きすぎるクラス", ""]
    for c in m["python"]["large_classes"]:
        out.append(
            f"- `{c['path']}:{c['line']}` {c['name']} メソッド {c['methods']} / {c['lines']} 行"
        )
    out += ["", "## 大きすぎるファイル", ""]
    for r in m["large_files"]:
        out.append(f"- `{r['path']}` {r['lines']} 行")
    out += ["", "## 循環依存", ""]
    for c in m["python"]["module_cycles"] + m["ts"]["module_cycles"]:
        out.append(f"- {' ⇄ '.join(c)}")
    if not (m["python"]["module_cycles"] or m["ts"]["module_cycles"]):
        out.append("- なし")
    out += ["", "## 重複(2か所以上に同じ8行)", ""]
    for g in m["duplication"]["groups"]:
        out.append(f"- {' と '.join(g['files'])}({g['windows']} 窓)")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description="設計の健康診断の計測(docs/health/README.md)")
    ap.add_argument(
        "--save", action="store_true", help="docs/health/metrics/<日付>.json に保存する"
    )
    args = ap.parse_args()

    # Windows の画面(cp932)でも日本語と記号を出せるようにする
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    m = collect()
    prev = previous()
    print(summary(m, prev))
    if args.save:
        METRICS_DIR.mkdir(parents=True, exist_ok=True)
        path = METRICS_DIR / f"{m['date']}.json"
        path.write_text(json.dumps(m, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"\n保存しました: {rel(path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
