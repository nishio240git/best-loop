"""テストの中身の強さを数える（カバレッジでは見えないところ）。

Do AI-Generated Tests Verify Anything?（arXiv 2612.22284）の分類にならい、テストごとに
いちばん強い確認で分ける:
  strong   具体的な値・比較・例外の種類を確かめる
  weak     あることだけを確かめる（真偽、None でない、空でない）
  trivial  常に通る（assertTrue(True) など）
  none     確認がない
あわせて AAA（準備・実行・確認）の区切りを見る:
  marked       # Arrange / # Act / # Assert（または 準備 / 実行 / 確認）の印が順に並ぶ
  interleaved  確認のあとに、確認でない文が続く（確認と実行が混ざっている）
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

RANK = {"none": 0, "trivial": 1, "weak": 2, "strong": 3}

_STRONG_METHODS = {
    "assertEqual",
    "assertAlmostEqual",
    "assertLess",
    "assertLessEqual",
    "assertGreater",
    "assertGreaterEqual",
    "assertRaises",
    "assertRaisesRegex",
    "assertIn",
    "assertNotIn",
    "assertCountEqual",
    "assertDictEqual",
    "assertListEqual",
    "assertSequenceEqual",
    "assertTupleEqual",
    "assertSetEqual",
    "assertRegex",
    "assertWarns",
    "assertLogs",
    "fail",
}
_WEAK_METHODS = {
    "assertTrue",
    "assertFalse",
    "assertIsNone",
    "assertIsNotNone",
    "assertIsInstance",
    "assertNotIsInstance",
    "assertNotEqual",
    "assertNotAlmostEqual",
    "assertIs",
    "assertIsNot",
}
_VALUE_OPS = (ast.Eq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn)
_MARKS = (
    ("arrange", re.compile(r"#\s*(arrange|準備)", re.IGNORECASE)),
    ("act", re.compile(r"#\s*(act|実行)\b", re.IGNORECASE)),
    ("assert", re.compile(r"#\s*(assert|確認)", re.IGNORECASE)),
)


@dataclass(frozen=True)
class TestInfo:
    """1つのテスト関数の判定。"""

    file: str
    name: str
    line: int
    strength: str
    aaa_marked: bool
    interleaved: bool


def _is_presence_literal(node: ast.expr) -> bool:
    """None / True / False / 0 / 空のコンテナなど、値の中身を確かめない比較相手。"""
    if isinstance(node, ast.Constant):
        return node.value in (None, True, False, 0, "", b"")
    if isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
        return not (node.elts if not isinstance(node, ast.Dict) else node.keys)
    return False


def _compare_strength(node: ast.expr) -> str:
    """bare assert や assertTrue(...) の中の式の強さ。"""
    if isinstance(node, ast.Constant):
        return "trivial" if node.value else "weak"
    if isinstance(node, ast.Compare):
        if all(isinstance(op, (ast.Is, ast.IsNot, ast.NotEq)) for op in node.ops):
            return "weak"
        others = [node.left, *node.comparators]
        if any(isinstance(op, _VALUE_OPS) for op in node.ops) and not any(
            _is_presence_literal(o) for o in others
        ):
            return "strong"
        return "weak"
    return "weak"


def _call_strength(call: ast.Call) -> str | None:
    """self.assertXxx(...) / pytest.raises(...) の強さ。確認でなければ None。"""
    func = call.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    if name == "raises":
        return "strong"
    if name in {"assertTrue", "assertFalse"} and call.args:
        inner = _compare_strength(call.args[0])
        if isinstance(call.args[0], ast.Constant):
            return "trivial"
        return inner
    if name in _STRONG_METHODS:
        return "strong"
    if name in _WEAK_METHODS:
        return "weak"
    return None


def _stmt_strength(stmt: ast.stmt) -> str | None:
    """文が確認ならその強さ。with self.subTest の中なども見る。"""
    best: str | None = None
    for node in ast.walk(stmt):
        s: str | None = None
        if isinstance(node, ast.Assert):
            s = _compare_strength(node.test)
        elif isinstance(node, ast.Call):
            s = _call_strength(node)
        if s is not None and (best is None or RANK[s] > RANK[best]):
            best = s
    return best


def _is_check_only(stmt: ast.stmt) -> bool:
    """文が確認だけでできているか（式文の確認、assert、確認だけを含むブロック）。"""
    if isinstance(stmt, ast.Assert):
        return True
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
        return _call_strength(stmt.value) is not None
    if isinstance(stmt, (ast.With, ast.For)):
        return all(_is_check_only(s) for s in stmt.body)
    return False


def _aaa_marked(lines: list[str]) -> bool:
    found: list[str] = []
    text = "\n".join(lines)
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError):
        return False
    for tok in toks:
        if tok.type != tokenize.COMMENT:
            continue
        for key, pat in _MARKS:
            if pat.search(tok.string) and key not in found:
                found.append(key)
    order = [k for k, _ in _MARKS]
    return found[:3] == order or (found == ["act", "assert"])


def analyze_python(repo: Path, rel: str) -> list[TestInfo]:
    """unittest / pytest のテスト関数（名前が test で始まるもの）を判定する。"""
    src = (repo / rel).read_text(encoding="utf-8")
    tree = ast.parse(src)
    lines = src.splitlines()
    result: list[TestInfo] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.name.startswith("test"):
            continue
        body = list(node.body)
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            body = body[1:]
        strengths = [s for s in (_stmt_strength(b) for b in body) if s is not None]
        strength = max(strengths, key=lambda s: RANK[s]) if strengths else "none"
        first_check = next((i for i, b in enumerate(body) if _is_check_only(b)), None)
        interleaved = first_check is not None and any(
            not _is_check_only(b) for b in body[first_check:]
        )
        end = getattr(node, "end_lineno", node.lineno) or node.lineno
        result.append(
            TestInfo(
                file=rel,
                name=node.name,
                line=node.lineno,
                strength=strength,
                aaa_marked=_aaa_marked(lines[node.lineno - 1 : end]),
                interleaved=interleaved,
            )
        )
    return result


_GTEST = re.compile(r"\bTEST(?:_F|_P)?\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)\s*\{")
_GMACRO = re.compile(r"\b(?:EXPECT|ASSERT)_([A-Z_]+)\s*\(")
_GSTRONG = {"EQ", "LT", "LE", "GT", "GE", "NEAR", "DOUBLE_EQ", "FLOAT_EQ", "STREQ", "THROW"}
_GSTRONG |= {"STRCASEEQ", "DEATH", "THAT"}
_GWEAK = {"NE", "NO_THROW", "ANY_THROW", "STRNE"}


def _args(text: str, start: int) -> str:
    """start（開きかっこの直後）から、対応する閉じかっこまでの中身。"""
    depth = 1
    for i in range(start, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return text[start:i]
    return text[start:]


def _body(text: str, start: int) -> str:
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return text[start:]


def analyze_gtest(repo: Path, rel: str) -> list[TestInfo]:
    """GoogleTest の TEST / TEST_F / TEST_P を判定する（文字列としての簡単な読み方）。"""
    text = (repo / rel).read_text(encoding="utf-8")
    result: list[TestInfo] = []
    for m in _GTEST.finditer(text):
        body = _body(text, m.end() - 1)
        best = "none"
        for mm in _GMACRO.finditer(body):
            kind = mm.group(1)
            if kind in _GSTRONG:
                s = "strong"
            elif kind in _GWEAK:
                s = "weak"
            elif kind in {"TRUE", "FALSE"}:
                arg = _args(body, mm.end())
                if arg.strip() in {"true", "false"}:
                    s = "trivial"
                elif re.search(r"[=<>]=|[<>]", arg):
                    s = "strong"
                else:
                    s = "weak"
            else:
                continue
            if RANK[s] > RANK[best]:
                best = s
        lines = body.splitlines()
        result.append(
            TestInfo(
                file=rel,
                name=f"{m.group(1)}.{m.group(2)}",
                line=text.count("\n", 0, m.start()) + 1,
                strength=best,
                aaa_marked=_aaa_marked([ln.replace("//", "#", 1) for ln in lines]),
                interleaved=False,
            )
        )
    return result


def summarize(tests: list[TestInfo]) -> dict[str, Any]:
    """評価の JSON に入れる要約（割合は 0〜1）。"""
    n = len(tests)

    def share(pred: Any) -> float:  # noqa: ANN401
        return round(sum(1 for t in tests if pred(t)) / n, 4) if n else 0.0

    return {
        "tests": n,
        "strong": share(lambda t: t.strength == "strong"),
        "weak": share(lambda t: t.strength == "weak"),
        "trivial": share(lambda t: t.strength == "trivial"),
        "no_assert": share(lambda t: t.strength == "none"),
        "aaa_marked": share(lambda t: t.aaa_marked),
        "interleaved": share(lambda t: t.interleaved),
        "weak_tests": [asdict(t) for t in tests if t.strength in ("weak", "trivial", "none")][:20],
    }
