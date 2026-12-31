"""best-loop init：差し込む側のリポジトリに、設定の雛形と権限の設定を置く。

  best-loop init            # .best-loop/config.json を作り、.claude/settings.json に禁止ルールを足す
  best-loop init --force    # config.json があっても雛形で上書きする

置くもの
  .best-loop/config.json   回すチェック・守るファイル・成績・レビュー観点（雛形。リポジトリに合わせて書き換える）
  .claude/settings.json    エージェントに仕様の承認や例外の受け入れをさせない禁止ルール（既存の設定に足す）
  .gitignore               .loop/（作業記録）と logs/
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loop.common import CONFIG_FILE, PLUGIN_ROOT, ROOT

# Edit のルールはファイルを書き換えるすべてのツール（Write を含む）に効く
DENY = [
    "Bash(best-loop approve:*)",
    "Bash(*best-loop approve*)",
    "Edit(**/approval.json)",
    "Edit(**/waivers.json)",
    "Edit(**/learned-checks.json)",
    "Edit(**/rebuilds.json)",
]
IGNORE = [".loop/", "logs/"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    if CONFIG_FILE.exists() and not args.force:
        print(f"そのまま: {CONFIG_FILE.relative_to(ROOT)}（上書きするなら --force）")
    else:
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PLUGIN_ROOT / "templates" / "config.json", CONFIG_FILE)
        print(
            f"作成: {CONFIG_FILE.relative_to(ROOT)}（gates をこのリポジトリのビルド・テストに書き換えてください）"
        )

    settings_path = ROOT / ".claude" / "settings.json"
    settings = (
        json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}
    )
    deny = settings.setdefault("permissions", {}).setdefault("deny", [])
    added = [d for d in DENY if d not in deny]
    deny.extend(added)
    if added:
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text(
            json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"追記: {settings_path.relative_to(ROOT)} の permissions.deny に {len(added)} 件")

    gi = ROOT / ".gitignore"
    lines = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
    missing = [x for x in IGNORE if x not in lines]
    if missing:
        with gi.open("a", encoding="utf-8") as f:
            f.write(
                ("\n" if lines and lines[-1] else "") + "# best-loop\n" + "\n".join(missing) + "\n"
            )
        print(f"追記: .gitignore に {', '.join(missing)}")
    print("次: 仕様を /speckit-specify で書き、best-loop approve specs/NNN-xxx で承認します。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
