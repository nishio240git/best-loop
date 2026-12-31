#!/bin/bash
# best-loop の Stop hook。Claude が止まろうとするたびに実行される。
#   パイプライン実行中（プロジェクトに .loop/state.json がある）→ best-loop gates の機械チェック
#   それ以外（設定がない・実行中でない・レビュー役のセッション）       → 何もしない（exit 0）
#   exit 0 → 止まってよい / exit 2 → 作業へ戻す（stderr が理由として Claude に渡る）
# 連続8回差し戻すと Claude Code 側が打ち切るので、無限ループにはならない。
PROJECT=${CLAUDE_PROJECT_DIR:-$(pwd)}
cd "$PROJECT" || exit 0
[ "${LOOP_ROLE:-}" = "reviewer" ] && exit 0
[ -f .best-loop/config.json ] && [ -f .loop/state.json ] || exit 0

PLUGIN_ROOT=${CLAUDE_PLUGIN_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}
mkdir -p logs
ts=$(date '+%Y-%m-%d %H:%M:%S')
if out=$(BEST_LOOP_PROJECT="$PROJECT" "$PLUGIN_ROOT/bin/best-loop" gates 2>&1); then
  echo "$ts PASS pipeline" >> logs/stop-hook.log
  exit 0
fi
echo "$ts BLOCK pipeline $(echo "$out" | grep -c '^\[FAIL\]') gate(s)" >> logs/stop-hook.log
echo "$out" >&2
echo "" >&2
echo "[FAIL] のゲートを直してから終えてください。仕様・.best-loop/config.json・変えてはいけないファイルを書き換えたり、テストを消したりして通すことはできません。" >&2
exit 2
