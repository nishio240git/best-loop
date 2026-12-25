#!/bin/bash
# best-loop の PreToolUse hook。ツール実行の「前」に呼ばれ、理由があれば拒否する。
#   - best-loop approve の自己実行（常に拒否。承認は人がターミナルから打つ前提）
#   - frozen なパスへの Edit/Write・git checkout/restore（パイプライン実行中だけ拒否）
# 判定は loop/guard.py（決定的なコード）。ここは入出力の変換だけ。
set -u
PROJECT=${CLAUDE_PROJECT_DIR:-$(pwd)}
PLUGIN_ROOT=${CLAUDE_PLUGIN_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
INPUT=$(cat)

deny() {
  jq -n --arg reason "$1" \
    '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: $reason}}'
  exit 0
}

TOOL=$(printf '%s' "$INPUT" | jq -r '.tool_name // ""')
REASON=""
case "$TOOL" in
  Bash)
    COMMAND=$(printf '%s' "$INPUT" | jq -r '.tool_input.command // ""')
    REASON=$(BEST_LOOP_PROJECT="$PROJECT" python3 "$PLUGIN_ROOT/loop/guard.py" bash-command "$COMMAND")
    ;;
  Edit | Write | NotebookEdit | MultiEdit)
    FILE=$(printf '%s' "$INPUT" | jq -r '.tool_input.file_path // .tool_input.notebook_path // ""')
    REASON=$(BEST_LOOP_PROJECT="$PROJECT" python3 "$PLUGIN_ROOT/loop/guard.py" edit-path "$FILE")
    ;;
esac

[ -n "$REASON" ] && deny "$REASON"
exit 0
