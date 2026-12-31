#!/bin/bash
# best-loop の PreToolUse hook。ツール実行の「前」に呼ばれ、理由があれば拒否する。
#   - best-loop approve の自己実行（常に拒否。承認は人がターミナルから打つ前提）
#   - frozen なパスへの Edit/Write・git checkout/restore、記録の書き換え、作業ツリーの一括巻き戻し
#     （パイプライン実行中だけ拒否）
# 判定と入出力（JSON）は loop/guard.py（決定的なコード。python3 だけで動き、jq は要らない）。
# python3 が動かないときは安全側で拒否する。
set -u
PROJECT=${CLAUDE_PROJECT_DIR:-$(pwd)}
PLUGIN_ROOT=${CLAUDE_PLUGIN_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
if ! out=$(BEST_LOOP_PROJECT="$PROJECT" python3 "$PLUGIN_ROOT/loop/guard.py" hook); then
  printf '%s\n' '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "best-loop の PreToolUse hook（loop/guard.py）が動かなかったので、安全側で拒否しました。"}}'
  exit 0
fi
[ -n "$out" ] && printf '%s\n' "$out"
exit 0
