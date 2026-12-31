#!/bin/bash
# best-loop リポジトリ自身の Stop hook（PR #1 の /goal デモ用）。
#   パイプライン実行中（.loop/state.json がある）→ 何もしない。機械チェックはプラグインの Stop hook が行う
#     （このリポジトリでパイプラインを回すときは claude --plugin-dir plugins/best-loop で起動する）
#   LOOPDEMO_HOOK=1 で起動したとき → PR #1 のデモ用チェック（check-tests.sh）
#   それ以外 → 何もしない（デモはわざとテストが落ちるので、ふだんの作業を差し戻さないため）
cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/../..}" || exit 0
[ -f .loop/state.json ] && exit 0
[ "${LOOPDEMO_HOOK:-0}" = "1" ] || exit 0
exec "$(dirname "$0")/check-tests.sh"
