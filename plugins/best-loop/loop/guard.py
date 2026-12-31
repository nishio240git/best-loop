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
_RECORDS = re.compile(r"(?<![\w-])(learned-checks|rebuilds|waivers|start|approval)\.json")
# ループの記録のディレクトリそのものを消す・動かす（作り直しの回数や学んだチェックが消えるため）
_LOOP_DIR_WRITE = re.compile(
    r"\b(rm|mv|find)\b[^|;&\n]*(^|[\s/'\"])\.loop(/|\b)|\.loop\b[^|;&\n]*-delete"
)
# 記録を書き換え・消しうる操作（完全ではない。主な抜け道をふさぐためのもの）。
# 2>/dev/null や 2>&1 は書き換えではないので数えない
_WRITES = re.compile(
    r"(?<![0-9&])>(?![&])(?!\s*/dev/null)|\b(rm|mv|cp|tee|truncate|dd|ln|unlink|install|remove)\b"
    r"|\bsed\b[^|;&\n]*\s-i|\bopen\(|write_text|\bjq\b"
)
# 作業ツリーをまとめて巻き戻す git 操作（frozen の確認や作業記録をすり抜けられるので、実行中は拒否）
_GIT_WIPE = re.compile(r"\bgit\b[^|;&\n]*\b(reset\s+--hard|stash|clean)\b")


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


def _touches_frozen(rel: str, patterns: list[str]) -> bool:
    """rel（ファイルかディレクトリ）が frozen なパスに当たるか、frozen なパスを含むか。"""
    if rel in (".", ""):
        return True  # git checkout . / git restore . は全部を巻き戻す
    if match_any(rel, patterns):
        return True
    prefix = rel.rstrip("/") + "/"
    for pat in patterns:
        bare = pat.rstrip("/*").rstrip("/")
        if bare == rel.rstrip("/") or pat.startswith(prefix):
            return True
    return False


def check_bash_command(command: str) -> str:
    if not command.strip():
        return ""
    if _APPROVE.search(command):
        return "best-loop approve はエージェントには禁止されています。人がターミナルから実行してください。"
    if not _loop_active():
        return ""
    if (_RECORDS.search(command) and _WRITES.search(command)) or _LOOP_DIR_WRITE.search(command):
        return (
            "learned-checks.json・rebuilds.json・start.json・waivers.json・approval.json と .loop/ は"
            "判定役と人が書く記録です。パイプライン実行中はエージェントが書き換えたり消したりできません"
            "（読むのは構いません）。"
        )
    if _GIT_WIPE.search(command):
        return (
            "git reset --hard・git stash・git clean はパイプライン実行中は禁止されています"
            "（作業ツリーをまとめて巻き戻すと、frozen の確認や作業記録が意味を失うため）。"
        )
    if _CHECKOUT.search(command):
        patterns = frozen_patterns()
        try:
            tokens = shlex.split(command)
        except ValueError:
            tokens = command.split()
        hit = sorted(
            {t for t in tokens if not t.startswith("-") and _touches_frozen(_rel(t), patterns)}
        )
        if hit:
            return (
                "frozen なパス（" + ", ".join(hit) + "）に対する git checkout/restore は"
                "パイプライン実行中は禁止されています。直す必要があるなら人に戻してください。"
            )
    return ""


def check_edit_path(file_path: str) -> str:
    if not file_path.strip() or not _loop_active():
        return ""
    if match_any(_rel(file_path), [*LOOP_PROTECTED, "*approval.json"]):
        return f"{file_path} は判定役と人が書く記録です。パイプライン実行中は変更できません。"
    if match_any(_rel(file_path), frozen_patterns()):
        return f"{file_path} は frozen なパスです。パイプライン実行中は変更できません（直す必要があるなら人に戻してください）。"
    return ""


def hook(raw: str) -> str:
    """PreToolUse hook の入力（JSON）を読み、拒否するなら hook の出力（JSON）を返す。許可なら空文字。

    読めない入力は安全側で拒否する（以前は jq がないと黙って許可になっていた）。
    """
    import json

    try:
        data = json.loads(raw)
        tool = str(data.get("tool_name") or "")
        tin = data.get("tool_input") or {}
    except (ValueError, AttributeError):
        reason = "best-loop の PreToolUse hook が入力を読めなかったので、安全側で拒否しました。"
    else:
        if tool == "Bash":
            reason = check_bash_command(str(tin.get("command") or ""))
        elif tool in ("Edit", "Write", "NotebookEdit", "MultiEdit"):
            reason = check_edit_path(str(tin.get("file_path") or tin.get("notebook_path") or ""))
        else:
            reason = ""
    if not reason:
        return ""
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        },
        ensure_ascii=False,
    )


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if argv == ["hook"]:
        out = hook(sys.stdin.read())
        if out:
            print(out)
        return 0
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
