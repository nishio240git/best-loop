"""関門1：人が仕様を承認する。Claude には実行させない（.claude/settings.json で禁止）。

  python3 loop/approve.py specs/001-rate-limiter

spec.md / plan.md / tasks.md がそろっているか確かめ、いま落ちているテスト（既知の失敗）を記録して
specs/<feature>/approval.json を書き、仕様一式と一緒にコミットする。
このコミットが実装の起点（base）になり、以降ゲートは「base から仕様が変わっていないか」
「既知の失敗以外にテストが落ちていないか」「base 時点のテストを削っていないか」を見る。
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loop.common import APPROVAL_NAME, ROOT, SPEC_FILES, git, parse_phases, write_json
from loop.gates import failing_tests


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("spec_dir", type=Path)
    ap.add_argument("--yes", action="store_true", help="確認を省く（自分で読み終えたとき）")
    ap.add_argument("--no-commit", action="store_true", help="コミットせず approval.json だけ書く")
    args = ap.parse_args(argv)

    spec_dir = (
        (ROOT / args.spec_dir).resolve() if not args.spec_dir.is_absolute() else args.spec_dir
    )
    missing = [n for n in SPEC_FILES if not (spec_dir / n).exists()]
    if missing:
        print(f"足りないファイル: {', '.join(missing)}（/speckit-plan, /speckit-tasks を先に）")
        return 1

    phases = parse_phases((spec_dir / "tasks.md").read_text(encoding="utf-8"))
    n_tasks = sum(len(p.tasks) for p in phases)
    failed, total = failing_tests()
    print(f"仕様: {spec_dir.relative_to(ROOT)}")
    print(f"タスク: {n_tasks} 件 / フェーズ {len(phases)} 個")
    for p in phases:
        print(f"  - {p.title}（{len(p.tasks)} 件）")
    print(f"テスト: {total} 件中 {len(failed)} 件がいま落ちている → 既知の失敗として記録")
    print("spec.md / plan.md / tasks.md を読み、この内容で実装を始めてよいか判断してください。")

    if not args.yes:
        if not sys.stdin.isatty():
            print("対話端末ではないので止めます。読み終えていれば --yes を付けてください。")
            return 1
        if input("承認しますか？ [y/N] ").strip().lower() != "y":
            print("承認しませんでした。")
            return 1

    approver = git("config", "user.name", check=False).strip() or "unknown"
    write_json(
        spec_dir / APPROVAL_NAME,
        {
            "feature": spec_dir.name,
            "approved_by": approver,
            "approved_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "known_failures": sorted(failed),
        },
    )
    if args.no_commit:
        print(f"{APPROVAL_NAME} を書きました。仕様一式と一緒にコミットすると承認が有効になります。")
        return 0
    rel = str(spec_dir.relative_to(ROOT))
    git("add", "--", rel)
    git("commit", "-m", f"仕様承認: {spec_dir.name}", "--", rel)
    print(f"承認をコミットしました: {git('rev-parse', '--short', 'HEAD').strip()}")
    print(f"次: loop/run.sh {rel}  （または対話で /loop-run {rel}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
