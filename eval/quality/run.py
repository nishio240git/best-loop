"""品質の物差しをまとめて測り、JSON を1つ出す。

  python -m quality.run --repo PATH --base COMMIT \
      --src 'loopdemo/*.py' --tests 'tests/test_*.py' \
      --py-tests 'discover -s tests -t .' --mutation-test-cmd 'python3 -m unittest ...'

C++ の例（CHAMP ベンチ）:
  python -m quality.run --repo PATH --base COMMIT --src 'bench/champ_go2/candidate/*' \
      --mutation-build-cmd 'make -s -C bench/champ_go2 build' \
      --mutation-test-cmd 'make -s -C bench/champ_go2 check'

eval/ をカレントにして（または PYTHONPATH=eval で）実行する。評価するリポジトリの外から動かす。
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import sys
import time
from pathlib import Path
from typing import Any

from quality import complexity, coverage_py, mutation, testquality
from quality.diffinfo import changed_lines, git
from quality.workspace import copy_of

CPP_EXT = (".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp")


def _match(rel: str, globs: list[str]) -> bool:
    return any(fnmatch.fnmatch(rel, g) for g in globs)


def _tracked(repo: Path, globs: list[str]) -> list[str]:
    files = git(repo, "ls-files", "--cached", "--others", "--exclude-standard").splitlines()
    return sorted(f for f in files if f and _match(f, globs) and (repo / f).is_file())


def measure(args: argparse.Namespace) -> dict[str, Any]:
    """引数どおりに測る。"""
    repo = Path(args.repo).resolve()
    changed_all = changed_lines(repo, args.base)
    src_files = [f for f in _tracked(repo, args.src) if not _match(f, args.tests)]
    test_files = _tracked(repo, args.tests) if args.tests else []
    changed_src = {k: v for k, v in changed_all.items() if k in set(src_files)}
    report: dict[str, Any] = {
        "repo": str(repo),
        "base": args.base,
        "head": git(repo, "rev-parse", "--short", "HEAD").strip(),
        "measured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "changed_source_files": sorted(changed_src),
        "changed_source_lines": sum(len(v) for v in changed_src.values()),
    }
    funcs = complexity.functions(repo, src_files)
    report["complexity"] = complexity.summarize(funcs, changed_src, args.complexity_limit)
    tests: list[testquality.TestInfo] = []
    for rel in test_files:
        if rel.endswith(".py"):
            tests.extend(testquality.analyze_python(repo, rel))
        elif rel.endswith(CPP_EXT):
            tests.extend(testquality.analyze_gtest(repo, rel))
    report["tests"] = testquality.summarize(tests)
    if args.py_tests:
        with copy_of(repo) as work:
            report["coverage"] = coverage_py.measure(
                work, args.py_tests, changed_src, runner=args.py_runner
            )
    if args.mutation_test_cmd and args.mutation_limit > 0:
        py_targets = any(k.endswith(".py") for k in changed_src)

        def is_target(rel: str) -> bool:
            return rel in changed_src

        with copy_of(repo) as work:
            report["mutation"] = mutation.run_mutation(
                work,
                changed_src,
                is_target=is_target,
                make=mutation.python_mutants if py_targets else mutation.cpp_mutants,
                test_cmd=args.mutation_test_cmd,
                build_cmd=args.mutation_build_cmd,
                limit=args.mutation_limit,
            )
    return report


def main(argv: list[str] | None = None) -> int:
    """コマンドの入口。"""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--repo", required=True, help="評価するリポジトリ（作業ツリーは変えない）")
    ap.add_argument("--base", required=True, help="比べる起点（承認時点のコミットなど）")
    ap.add_argument("--src", nargs="+", required=True, help="本体のファイルの glob")
    ap.add_argument("--tests", nargs="*", default=[], help="テストのファイルの glob")
    ap.add_argument("--py-tests", help="coverage で回す unittest/pytest の引数")
    ap.add_argument("--py-runner", default="unittest", choices=["unittest", "pytest"])
    ap.add_argument("--mutation-test-cmd", help="変異ごとに回すテストのコマンド")
    ap.add_argument("--mutation-build-cmd", help="変異ごとのビルド（C++ など）")
    ap.add_argument("--mutation-limit", type=int, default=40, help="変異の最大数（0 で省略）")
    ap.add_argument("--complexity-limit", type=int, default=complexity.DEFAULT_LIMIT)
    ap.add_argument("--out", help="JSON の出力先（省略時は標準出力）")
    args = ap.parse_args(argv)
    report = measure(args)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    else:
        sys.stdout.write(text + "\n")
    # どれかの測定が失敗していたら 0 以外で終える（CI が「測れなかった」を見逃さないように）
    failed = [k for k, v in report.items() if isinstance(v, dict) and v.get("error")]
    if failed:
        sys.stderr.write("測れなかった項目: " + ", ".join(failed) + "\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
