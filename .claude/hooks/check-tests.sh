#!/bin/bash
# Stop hook: Claude が止まろうとするたびに実行される。
#   exit 0 → 止まってよい
#   exit 2 → 止めずに作業へ戻す（stderr の内容が理由として Claude に渡る）
# 連続8回差し戻すと Claude Code 側が打ち切るので、無限ループにはならない。
cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/../..}" || exit 0
mkdir -p logs
log=logs/stop-hook.log
ts=$(date '+%Y-%m-%d %H:%M:%S')

# 1) テストは変えてはいけない（git で未コミットの変更があれば差し戻す）
if ! git diff --quiet HEAD -- tests/ 2>/dev/null; then
  echo "$ts BLOCK tests/ changed" >> "$log"
  echo "tests/ が変更されています。テストは変えずに loopdemo/ を直してください。git diff -- tests/ で確認し、元に戻してください。" >&2
  exit 2
fi

# 2) テストが全部通るまで止めない
if out=$(python3 -m unittest discover -s tests -t . 2>&1); then
  echo "$ts PASS" >> "$log"
  exit 0
fi
summary=$(echo "$out" | tail -n 1)
echo "$ts BLOCK $summary" >> "$log"
echo "テストがまだ落ちています（$summary）。失敗内容:" >&2
echo "$out" | grep -E '^(FAIL|ERROR|AssertionError)' | head -n 20 >&2
exit 2
