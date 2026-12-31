"""best-loop コマンド。

best-loop init [--force]            このリポジトリに設定の雛形（.best-loop/config.json）と権限の設定を置く
best-loop approve specs/NNN-xxx     関門1：人が仕様を承認する（エージェントには禁止）
best-loop run specs/NNN-xxx         承認済みの仕様を、実装 → チェック → レビュー → PR 本文まで回す（ヘッドレス）
best-loop run specs/NNN-xxx --review
best-loop gates [--phase P]         機械チェックだけ回す
best-loop score                     成績だけ測って記録する
best-loop judge --feature F --round N
best-loop ctl <サブコマンド>         run.sh とスキルが使う小さな操作（best-loop ctl -h）
best-loop where                     プラグインの場所（PATH に足すとき）
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

# 古い Python で動かされたときの案内
if sys.version_info < (3, 10):  # noqa: UP036
    sys.exit("best-loop には Python 3.10 以上が必要です（BEST_LOOP_PYTHON で指定できます）")


def cmd_score(argv: list[str]) -> int:
    from loop.common import ConfigError, load_config, load_state, resolve_spec_dir
    from loop.gates import check_thresholds, record_score, run_score, score_thresholds

    try:
        config = load_config()
    except ConfigError as e:
        print(e, file=sys.stderr)
        return 2
    state = load_state() or {}
    spec_dir = resolve_spec_dir(state["spec_dir"]) if state.get("spec_dir") else None
    data, err = run_score(config)
    if data is None:
        print(err, file=sys.stderr)
        return 2
    record_score(data, spec_dir.name if spec_dir else None)
    print(json.dumps(data, ensure_ascii=False))
    problems = check_thresholds(data, score_thresholds(config, spec_dir))
    for p in problems:
        print(f"目標未達: {p}", file=sys.stderr)
    return 2 if problems else 0


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, argv = sys.argv[1], sys.argv[2:]
    if cmd == "where":
        print(PLUGIN_ROOT)
        return 0
    if cmd == "run":
        os.execvp("bash", ["bash", str(PLUGIN_ROOT / "loop" / "run.sh"), *argv])
    if cmd == "init":
        from loop import init

        return init.main(argv)
    if cmd == "approve":
        from loop import approve

        return approve.main(argv)
    if cmd == "gates":
        from loop import gates

        return gates.main(argv)
    if cmd == "judge":
        from loop import review_judge

        return review_judge.main(argv)
    if cmd == "ctl":
        from loop import loopctl

        return loopctl.main(argv)
    if cmd == "score":
        return cmd_score(argv)
    print(f"知らないコマンドです: {cmd}\n{__doc__}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
