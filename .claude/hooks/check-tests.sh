#!/bin/bash
# Stop hook: Claude が止まろうとするたびに実行される。
#   exit 0 → 止まってよい
#   exit 2 → 止めずに作業へ戻す（stderr の内容が理由として Claude に渡る）
# 無限ループを防ぐため、差し戻しが LOOPDEMO_MAX_BLOCKS 回（既定 8）続いたら止めてよいことにする。
cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/../..}" || exit 0
mkdir -p logs
log=logs/stop-hook.log
count=logs/stop-hook.blocks
ts=$(date '+%Y-%m-%d %H:%M:%S')

block() { # $1 = ログの理由, $2 = Claude に渡す理由
  n=$(($(cat "$count" 2> /dev/null || echo 0) + 1))
  echo "$n" > "$count"
  if [ "$n" -gt "${LOOPDEMO_MAX_BLOCKS:-8}" ]; then
    echo "$ts GIVEUP after $((n - 1)) blocks: $1" >> "$log"
    exit 0
  fi
  echo "$ts BLOCK $1" >> "$log"
  echo "$2" >&2
  exit 2
}

if ! git rev-parse --is-inside-work-tree > /dev/null 2>&1; then
  echo "git のリポジトリの中で動かしてください（tests/ が変わっていないかを git で確かめます）。" >&2
  exit 0
fi

# 1) テストは変えてはいけない: 未コミットの変更・未追跡のファイル・開始時点（LOOPDEMO_BASE）からのコミット
base=${LOOPDEMO_BASE:-HEAD}
if ! git diff --quiet "$base" -- tests/ || [ -n "$(git status --porcelain --untracked-files=all -- tests/)" ]; then
  block "tests/ changed" "tests/ が変更されています（コミットや新しいファイルも含む）。テストは変えずに loopdemo/ を直してください。git diff $base -- tests/ と git status -- tests/ で確認し、元に戻してください。"
fi

# 2) テストが全部通るまで止めない（PYTHONSAFEPATH: リポジトリ直下のファイルが標準ライブラリの unittest を隠せないようにする）
if out=$(PYTHONSAFEPATH=1 python3 -m unittest discover -s tests -t . 2>&1); then
  rm -f "$count"
  echo "$ts PASS" >> "$log"
  exit 0
fi
summary=$(echo "$out" | tail -n 1)
block "$summary" "テストがまだ落ちています（$summary）。失敗内容:
$(echo "$out" | grep -E '^(FAIL|ERROR|AssertionError)' | head -n 20)"
