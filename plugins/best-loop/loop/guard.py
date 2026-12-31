"""PreToolUse hook（hooks/guard.sh）の判定本体。

  guard.py bash-command "<command>"   # Bash ツールの command
  guard.py edit-path "<file_path>"    # Edit/Write/NotebookEdit の対象パス

拒否するときは理由を1行 print して終了コード 0（hooks/guard.sh がそれを JSON の
permissionDecision: deny に変換する）。許可するときは何も print しない。

拒否するもの:
  1. best-loop approve の自己実行（常に。承認は人がターミナルから打つ前提）
  2. frozen なパス（.best-loop/config.json の protect.frozen + 組み込み）への
     Edit/Write・git checkout/restore（パイプライン実行中だけ。.loop/state.json がある間）
  3. 判定役が書く記録（学んだチェック learned-checks.json、作り直しの記録 rebuilds.json、
     開始時点の記録 start.json、人が書く waivers.json）への Edit/Write と、それらを書き換え・消すシェルコマンド（パイプライン実行中だけ）
"""

from __future__ import annotations

import re
import shlex
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loop.common import BUILTIN_FROZEN, LOOP_PROTECTED, ROOT, load_config, load_state, match_any

# best-loop approve の直接呼び出しだけでなく、bin/best-loop を経由しない
# cli.py / approve.py への直接呼び出しも拾う。シェルの区切り（|;&改行）はまたがない。
_APPROVE = re.compile(
    r"best[-_]?loop\b[^|;&\n]*\bapprove\b"
    r"|\bapprove\.py\b"
    r"|\bcli\.py\b[^|;&\n]*\bapprove\b"
    r"|\bloop\.approve\b",
    re.IGNORECASE,
)
_CHECKOUT = re.compile(r"\bgit\b[^|;&\n]*\b(checkout|restore)\b")
_RECORDS = re.compile(r"(learned-checks|rebuilds|waivers|start)\.json")
# 記録を書き換え・消しうる操作（完全ではない。主な抜け道をふさぐためのもの）
_WRITES = re.compile(
    r">|\b(rm|mv|cp|tee|truncate|dd|ln|unlink|install)\b|\bsed\b[^|;&\n]*\s-i|\bopen\(|write_text|\bjq\b"
)


def frozen_patterns() -> list[str]:
    try:
        config = load_config(required=False)
    except Exception:
        config = {}
    protect = config.get("protect") or {}
    return [*BUILTIN_FROZEN, *[str(p) for p in protect.get("frozen", [])]]


def _loop_active() -> bool:
    return load_state() is not None


def _rel(token: str) -> str:
    p = Path(token)
    try:
        return str((p if p.is_absolute() else ROOT / p).resolve().relative_to(ROOT))
    except ValueError:
        return token


def check_bash_command(command: str) -> str:
    if not command.strip():
        return ""
    if _APPROVE.search(command):
        return "best-loop approve はエージェントには禁止されています。人がターミナルから実行してください。"
    if _loop_active() and _RECORDS.search(command) and _WRITES.search(command):
        return (
            "learned-checks.json・rebuilds.json・start.json・waivers.json は判定役と人が書く記録です。"
            "パイプライン実行中はエージェントが書き換えたり消したりできません（読むのは構いません）。"
        )
    if _loop_active() and _CHECKOUT.search(command):
        patterns = frozen_patterns()
        try:
            tokens = shlex.split(command)
        except ValueError:
            tokens = command.split()
        hit = sorted({t for t in tokens if not t.startswith("-") and match_any(_rel(t), patterns)})
        if hit:
            return (
                "frozen なパス（" + ", ".join(hit) + "）に対する git checkout/restore は"
                "パイプライン実行中は禁止されています。直す必要があるなら人に戻してください。"
            )
    return ""


def check_edit_path(file_path: str) -> str:
    if not file_path.strip() or not _loop_active():
        return ""
    if match_any(_rel(file_path), LOOP_PROTECTED):
        return f"{file_path} は判定役と人が書く記録です。パイプライン実行中は変更できません。"
    if match_any(_rel(file_path), frozen_patterns()):
        return f"{file_path} は frozen なパスです。パイプライン実行中は変更できません（直す必要があるなら人に戻してください）。"
    return ""


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) != 2:
        return 0
    kind, value = argv
    if kind == "bash-command":
        reason = check_bash_command(value)
    elif kind == "edit-path":
        reason = check_edit_path(value)
    else:
        reason = ""
    if reason:
        print(reason)
    return 0


if __name__ == "__main__":
    sys.exit(main())
