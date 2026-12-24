#!/bin/bash
# Stop hook の入口。Claude が止まろうとするたびに実行される。
#   パイプライン実行中（.loop/state.json がある）→ loop/gates.py の機械チェック
#   それ以外                                     → PR #1 のデモ用チェック（check-tests.sh）
#   exit 0 → 止まってよい / exit 2 → 作業へ戻す（stderr が理由として Claude に渡る）
# 連続8回差し戻すと Claude Code 側が打ち切るので、無限ループにはならない。
cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/../..}" || exit 0

# レビュー役のセッションはコードを直さないので、ゲートで止めない
[ "${LOOP_ROLE:-}" = "reviewer" ] && exit 0

if [ ! -f .loop/state.json ]; then
  exec "$(dirname "$0")/check-tests.sh"
fi

py=${LOOP_PYTHON:-python3}
[ -x .venv/bin/python ] && [ -z "${LOOP_PYTHON:-}" ] && py=.venv/bin/python
mkdir -p logs
ts=$(date '+%Y-%m-%d %H:%M:%S')
if out=$("$py" loop/gates.py 2>&1); then
  echo "$ts PASS pipeline" >> logs/stop-hook.log
  exit 0
fi
echo "$ts BLOCK pipeline $(echo "$out" | grep -c '^\[FAIL\]') gate(s)" >> logs/stop-hook.log
echo "$out" >&2
echo "" >&2
echo "[FAIL] のゲートを直してから終えてください。spec.md・plan.md を書き換えたり、テストを消したりして通すことはできません。" >&2
exit 2
