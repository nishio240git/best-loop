"""Python の変更行・変更分岐のカバレッジを coverage.py で測る。

全体の数字ではなく、base から変えた行に限る（古いコードに引っ張られないため）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from quality.workspace import run


def measure(
    workdir: Path,
    test_args: str,
    changed: dict[str, set[int]],
    runner: str = "unittest",
    timeout: int = 900,
) -> dict[str, Any]:
    """workdir（リポジトリの写し）でテストを coverage 付きで回し、変更行の割合を返す。"""
    py = sys.executable
    rc, out = run(f"{py} -m coverage run --branch -m {runner} {test_args}", workdir, timeout)
    rc_json, out_json = run(f"{py} -m coverage json -q -o .bl-cov.json", workdir, 120)
    if rc_json != 0:
        return {"error": f"coverage json failed: {out_json[-400:]}", "tests_rc": rc}
    data = json.loads((workdir / ".bl-cov.json").read_text(encoding="utf-8"))
    files = data.get("files", {})
    stmt_hit = stmt_all = br_hit = br_all = 0
    per_file: dict[str, dict[str, Any]] = {}
    for rel, lines in changed.items():
        if not rel.endswith(".py") or rel not in files:
            continue
        f = files[rel]
        executed = set(f.get("executed_lines", []))
        missing = set(f.get("missing_lines", []))
        statements = (executed | missing) & lines
        hit = executed & lines
        arcs_done = [a for a in f.get("executed_branches", []) if a[0] in lines]
        arcs_miss = [a for a in f.get("missing_branches", []) if a[0] in lines]
        stmt_hit += len(hit)
        stmt_all += len(statements)
        br_hit += len(arcs_done)
        br_all += len(arcs_done) + len(arcs_miss)
        per_file[rel] = {
            "uncovered_lines": sorted(statements - hit),
            "missing_branches": arcs_miss,
        }
    return {
        "tests_rc": rc,
        "changed_line_coverage": round(stmt_hit / stmt_all, 4) if stmt_all else None,
        "changed_branch_coverage": round(br_hit / br_all, 4) if br_all else None,
        "changed_statements": stmt_all,
        "changed_branches": br_all,
        "total_line_coverage": round(data["totals"]["percent_covered"] / 100, 4),
        "files": per_file,
        "tests_output_tail": out[-400:] if rc != 0 else "",
    }
