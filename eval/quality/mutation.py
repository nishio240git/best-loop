"""変えた行だけに絞った小さなミューテーション（わざと壊して、テストが落ちるか）。

カバレッジは「通ったか」しか見ないので、テストが値を確かめているかはこちらで見る
（arXiv 2612.22284）。生き残った変異の一覧は、実装役に返す材料にもなる。

  Python: ast で変えた行の演算子・定数・return を1か所ずつ入れ替える
  C++:    変えた行の演算子を文字列として1か所ずつ入れ替える（ビルドが通らない変異は数えない）
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from quality.workspace import TIMEOUT_RC, run

_CMP_SWAP: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
}
_BIN_SWAP: dict[type[ast.operator], type[ast.operator]] = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Div,
    ast.Div: ast.Mult,
}


@dataclass(frozen=True)
class Mutant:
    """1つの変異と、その結果。"""

    file: str
    line: int
    kind: str
    status: str = "pending"  # killed / survived / invalid / timeout


def _py_points(tree: ast.AST, lines: set[int]) -> list[tuple[int, str]]:
    """(ast.walk の中の位置, 種類) の一覧。変えた行にある節点だけ。"""
    points: list[tuple[int, str]] = []
    for i, node in enumerate(ast.walk(tree)):
        if getattr(node, "lineno", None) not in lines:
            continue
        if isinstance(node, ast.Compare) and type(node.ops[0]) in _CMP_SWAP:
            points.append((i, f"compare {type(node.ops[0]).__name__}"))
        elif isinstance(node, ast.BinOp) and type(node.op) in _BIN_SWAP:
            points.append((i, f"arith {type(node.op).__name__}"))
        elif isinstance(node, ast.BoolOp):
            points.append((i, f"bool {type(node.op).__name__}"))
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            points.append((i, "drop not"))
        elif isinstance(node, ast.Constant) and type(node.value) in (int, float):
            points.append((i, "number +1"))
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            points.append((i, "bool constant"))
        elif isinstance(node, ast.Return) and node.value is not None:
            points.append((i, "return None"))
    return points


class _Apply(ast.NodeTransformer):
    def __init__(self, target: int, order: dict[int, int]) -> None:
        self.target = target
        self.order = order  # id(node) -> walk の位置

    def visit(self, node: ast.AST) -> Any:  # noqa: ANN401  ast の戻りは節点の種類による
        if self.order.get(id(node)) == self.target:
            return self._mutate(node)
        return self.generic_visit(node)

    @staticmethod
    def _mutate(node: ast.AST) -> ast.AST:
        if isinstance(node, ast.Compare):
            node.ops[0] = _CMP_SWAP[type(node.ops[0])]()
        elif isinstance(node, ast.BinOp):
            node.op = _BIN_SWAP[type(node.op)]()
        elif isinstance(node, ast.BoolOp):
            node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
        elif isinstance(node, ast.UnaryOp):
            return node.operand
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            node.value = not node.value
        elif isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            node.value = node.value + 1
        elif isinstance(node, ast.Return):
            node.value = ast.Constant(value=None)
        return node


def python_mutants(src: str, lines: set[int]) -> list[tuple[int, str, int, str]]:
    """(位置, 種類, 行, 変異後のソース) の一覧。"""
    tree = ast.parse(src)
    out = []
    for idx, kind in _py_points(tree, lines):
        fresh = ast.parse(src)
        order = {id(n): i for i, n in enumerate(ast.walk(fresh))}
        node = list(ast.walk(fresh))[idx]
        line = int(getattr(node, "lineno", 0))
        mutated = _Apply(idx, order).visit(fresh)
        out.append((idx, kind, line, ast.unparse(ast.fix_missing_locations(mutated))))
    return out


_CPP_OPS = [
    (" <= ", " < "),
    (" < ", " <= "),
    (" >= ", " > "),
    (" > ", " >= "),
    (" == ", " != "),
    (" != ", " == "),
    (" + ", " - "),
    (" - ", " + "),
    (" * ", " / "),
    (" / ", " * "),
    (" && ", " || "),
    (" || ", " && "),
    ("true", "false"),
    ("false", "true"),
]


def cpp_mutants(src: str, lines: set[int]) -> list[tuple[int, str, int, str]]:
    """変えた行の演算子を1か所ずつ入れ替えたソースの一覧。コメント行は飛ばす。"""
    rows = src.splitlines(keepends=True)
    out = []
    k = 0
    for n in sorted(lines):
        if n < 1 or n > len(rows):
            continue
        row = rows[n - 1]
        code = row.split("//", 1)[0]
        if code.strip().startswith(("#", "*", "/*")):
            continue
        for old, new in _CPP_OPS:
            pat = re.compile(r"\b" + old + r"\b") if old.isalpha() else re.compile(re.escape(old))
            for m in pat.finditer(code):
                mutated_row = row[: m.start()] + new + row[m.end() :]
                text = "".join([*rows[: n - 1], mutated_row, *rows[n:]])
                out.append((k, f"{old.strip()} -> {new.strip()}", n, text))
                k += 1
    return out


def _sample(items: list[Any], limit: int) -> list[Any]:
    if len(items) <= limit:
        return items
    step = len(items) / limit
    return [items[int(i * step)] for i in range(limit)]


def run_mutation(  # noqa: PLR0913  変異の回し方を呼び出し側で決める
    workdir: Path,
    changed: dict[str, set[int]],
    *,
    is_target: Callable[[str], bool],
    make: Callable[[str, set[int]], list[tuple[int, str, int, str]]],
    test_cmd: str,
    build_cmd: str | None = None,
    limit: int = 40,
    timeout: int = 300,
) -> dict[str, Any]:
    """workdir（写し）で変異を1つずつ入れ、テストを回す。"""
    if build_cmd:
        rc, out = run(build_cmd, workdir, timeout * 3)
        if rc != 0:
            return {"error": "build failed before mutation", "output": out[-400:]}
    rc, out = run(test_cmd, workdir, timeout)
    if rc != 0:
        return {"error": "tests are not green before mutation", "output": out[-400:]}
    plan: list[tuple[str, int, str, int, str]] = []
    for rel, lines in sorted(changed.items()):
        if not is_target(rel):
            continue
        src = (workdir / rel).read_text(encoding="utf-8")
        plan.extend((rel, *m) for m in make(src, lines))
    results: list[Mutant] = []
    for rel, _idx, kind, line, text in _sample(plan, limit):
        path = workdir / rel
        original = path.read_text(encoding="utf-8")
        path.write_text(text, encoding="utf-8")
        try:
            if build_cmd:
                brc, _ = run(build_cmd, workdir, timeout * 3)
                if brc != 0:
                    results.append(Mutant(rel, line, kind, "invalid"))
                    continue
            trc, _ = run(test_cmd, workdir, timeout)
            status = "timeout" if trc == TIMEOUT_RC else ("killed" if trc != 0 else "survived")
            results.append(Mutant(rel, line, kind, status))
        finally:
            path.write_text(original, encoding="utf-8")
    if build_cmd:
        run(build_cmd, workdir, timeout * 3)
    killed = sum(1 for r in results if r.status in ("killed", "timeout"))
    survived = [r for r in results if r.status == "survived"]
    scored = killed + len(survived)
    return {
        "mutants_possible": len(plan),
        "mutants_run": len(results),
        "invalid": sum(1 for r in results if r.status == "invalid"),
        "killed": killed,
        "survived": len(survived),
        "mutation_score": round(killed / scored, 4) if scored else None,
        "survivors": [asdict(r) for r in survived[:30]],
    }
