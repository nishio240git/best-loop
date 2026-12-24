#!/bin/bash
# best-loop リポジトリ自身の Stop hook（PR #1 の /goal デモ用）。
#   パイプライン実行中（.loop/state.json がある）→ 何もしない。機械チェックはプラグインの Stop hook が行う
#     （このリポジトリでパイプラインを回すときは claude --plugin-dir plugins/best-loop で起動する）
#   それ以外 → PR #1 のデモ用チェック（check-tests.sh）
cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/../..}" || exit 0
[ -f .loop/state.json ] && exit 0
exec "$(dirname "$0")/check-tests.sh"
