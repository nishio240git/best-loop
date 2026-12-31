"""プロジェクトの Python で unittest を走らせ、落ちたテスト ID を JSON 1行で出す（gates.py から呼ぶ）。

  python unittest_ids.py [--top DIR] tests other/tests

--top はテストを import するときの起点（既定はプロジェクト直下）。
"""

from __future__ import annotations

import io
import json
import os
import sys
import unittest


def main(argv: list[str]) -> int:
    root = os.getcwd()
    if argv[:1] == ["--top"]:
        root = os.path.abspath(argv[1])
        argv = argv[2:]
    dirs = [os.path.abspath(d) for d in argv]
    # このスクリプトの場所ではなく、起点のディレクトリから import できるようにする
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path = [p for p in sys.path if os.path.abspath(p or ".") != here]
    sys.path.insert(0, root)
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    missing = [os.path.relpath(d, root) for d in dirs if not os.path.isdir(d)]
    for d in dirs:
        if os.path.isdir(d):
            suite.addTests(loader.discover(start_dir=d, top_level_dir=root))
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    failed = {t.id() for t, _ in result.failures + result.errors}
    failed |= {t.id() for t in result.unexpectedSuccesses}
    skipped = {t.id() for t, _ in result.skipped}
    print(
        json.dumps(
            {
                "total": result.testsRun,
                "failing": sorted(failed),
                "skipped": sorted(skipped),
                "missing_dirs": missing,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
