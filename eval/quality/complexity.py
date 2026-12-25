"""関数ごとの循環的複雑度と、複雑さの偏り（erosion）を測る。

lizard（Python と C++ の両方を読める）を使う。ゲートの ruff C90 や clang-tidy とは別の道具。
erosion は Metrics-in-the-Loop（arXiv 2611.23817）の E_tau:
  複雑度が tau を超える関数に集まった「複雑度 x sqrt(行数)」の割合。0 に近いほどよい。
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

DEFAULT_LIMIT = 10


@dataclass(frozen=True)
class Function:
    """1つの関数の測定値。"""

    file: str
    name: str
    start: int
    end: int
    ccn: int
    nloc: int


def _lizard() -> Any:  # noqa: ANN401  外部ライブラリのモジュールそのもの
    try:
        import lizard  # type: ignore[import-untyped]  # noqa: PLC0415
    except ImportError as e:  # pragma: no cover - 入っていない環境向けの案内
        msg = "lizard が要ります: pip install lizard"
        raise RuntimeError(msg) from e
    return lizard


def functions(repo: Path, files: list[str]) -> list[Function]:
    """files（repo からの相対パス）の関数を全部測る。"""
    lizard = _lizard()
    result: list[Function] = []
    for rel in files:
        info = lizard.analyze_file(str(repo / rel))
        result.extend(
            Function(
                file=rel,
                name=str(f.long_name),
                start=int(f.start_line),
                end=int(f.end_line),
                ccn=int(f.cyclomatic_complexity),
                nloc=int(f.nloc),
            )
            for f in info.function_list
        )
    return result


def erosion(funcs: list[Function], tau: int = DEFAULT_LIMIT) -> float:
    """E_tau。関数がなければ 0。"""
    total = sum(f.ccn * math.sqrt(f.nloc) for f in funcs)
    if total == 0:
        return 0.0
    heavy = sum(f.ccn * math.sqrt(f.nloc) for f in funcs if f.ccn > tau)
    return heavy / total


def touched(funcs: list[Function], changed: dict[str, set[int]]) -> list[Function]:
    """変わった行を1行でも含む関数。"""
    return [f for f in funcs if any(f.start <= n <= f.end for n in changed.get(f.file, set()))]


def summarize(
    funcs: list[Function], changed: dict[str, set[int]], limit: int = DEFAULT_LIMIT
) -> dict[str, Any]:
    """評価の JSON に入れる要約。"""
    hit = touched(funcs, changed)
    over = sorted((f for f in hit if f.ccn > limit), key=lambda f: -f.ccn)
    return {
        "functions": len(funcs),
        "erosion_e10": round(erosion(funcs, 10), 4),
        "max_ccn": max((f.ccn for f in funcs), default=0),
        "changed_functions": len(hit),
        "changed_over_limit": [asdict(f) for f in over],
        "limit": limit,
    }
