#!/bin/bash
# 承認済みの仕様から「実装ループ → 観点別レビュー → 判定 → PR 本文」までを回す（ヘッドレス）。
#
#   best-loop run specs/001-xxx            # 最初から
#   best-loop run specs/001-xxx --review   # 実装を飛ばし、レビューの次のラウンドから
#
# 差し込んだ側のリポジトリ（プロジェクト）の中で実行する。先に人が仕様を承認しておく（best-loop approve）。
# 終了コード 0 = PASS（PR 本文ができた） / 20 = ESCALATE（人の判断が必要） / それ以外 = エラー
#
# 環境変数
#   LOOP_PERSPECTIVES      レビュー観点（既定は .best-loop/config.json の review.perspectives）
#   LOOP_MAX_ROUNDS        レビューの上限ラウンド（既定は設定の review.max_rounds、なければ 3）
#   LOOP_PERMISSION_MODE   実装役の権限モード（既定 auto）
#   LOOP_CLAUDE_ARGS       claude に足す引数（例: プラグインを入れていないとき --plugin-dir /path/to/plugins/best-loop）
#   LOOP_CREATE_PR=1       PASS したらコミットして draft PR を作る（既定は作らず、コマンドを表示）
#   CLAUDE_BIN             claude コマンド（テスト用に差し替え可）
set -euo pipefail

SPEC_DIR=${1:?usage: best-loop run specs/NNN-xxx [--review]}
MODE=${2:-}
PLUGIN_ROOT=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)
BL="$PLUGIN_ROOT/bin/best-loop"
ROOT=${BEST_LOOP_PROJECT:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}
export BEST_LOOP_PROJECT=$ROOT
cd "$ROOT"
SPEC_DIR=${SPEC_DIR%/}
FEATURE=$(basename "$SPEC_DIR")
FDIR=.loop/$FEATURE
CLAUDE=${CLAUDE_BIN:-claude}
read -r CFG_PERSPECTIVES CFG_MAX_ROUNDS < <("$BL" ctl review-settings)
PERSPECTIVES=${LOOP_PERSPECTIVES:-$CFG_PERSPECTIVES}
MAX_ROUNDS=${LOOP_MAX_ROUNDS:-$CFG_MAX_ROUNDS}
PERM=${LOOP_PERMISSION_MODE:-auto}
# shellcheck disable=SC2206
EXTRA=(${LOOP_CLAUDE_ARGS:-})
mkdir -p "$FDIR/logs"

say() { echo "[loop] $*" | tee -a "$FDIR/run.log"; }

"$BL" ctl start "$SPEC_DIR"
trap '"$BL" ctl stop' EXIT

# 実装役：Stop hook（プラグインの hooks/stop-gate.sh）がゲートを通るまで止まらせない
implementer() { # $1 = 指示, $2 = ログ名
  # stdin は /dev/null にする: つけないと --output-format stream-json がこのプロセスの標準入力を
  # 消費し、呼び出し元の `while read -r phase; do ...; done < <(...)` のプロセス置換のパイプが
  # EOF になって、複数フェーズの仕様で2周目以降が黙って実行されなくなる。
  "$CLAUDE" -p "$1" "${EXTRA[@]}" --permission-mode "$PERM" --output-format stream-json --verbose \
    > "$FDIR/logs/$2.jsonl" < /dev/null
}

escalate() { # $1 = 理由
  {
    echo "# 人の判断が必要です: $FEATURE"
    echo
    echo "$1"
    echo
    echo "## できること"
    echo "- 指摘を受け入れる（直さない）: .loop/$FEATURE/waivers.json に"
    echo '  [{"file": "...", "title": "...", "reason": "...", "by": "名前"}] を書き、best-loop run '"$SPEC_DIR"' --review'
    echo "- 自分で直す・方針を指示する: 直してから best-loop run $SPEC_DIR --review"
    echo "- 仕様が悪い: 仕様を直して承認し直す（best-loop approve $SPEC_DIR）"
  } > "$FDIR/escalation.md"
  say "ESCALATE: $1"
  say "→ $FDIR/escalation.md"
  exit 20
}

# ---- 段階2: フェーズごとの実装ループ ----------------------------------------
if [ "$MODE" != "--review" ]; then
  while read -r phase; do
    [ -z "$phase" ] && continue
    say "実装: $phase"
    "$BL" ctl phase "$phase"
    implementer "/speckit-implement $SPEC_DIR/tasks.md のうち『$phase』のタスクだけを実装し、終えたタスクを [x] にしてください。ほかのフェーズには手を付けないでください。$SPEC_DIR の仕様一式（tasks.md のチェック以外）、.best-loop/config.json と、そこで変えてはいけないとされたファイル、承認時点からあるテストは変えません。機械チェックは best-loop gates で確かめられます。タスクを [x] にする前に、実際に best-loop gates（または該当コマンド）を実行し、その生の出力を自分で読んで確認してください。実行結果の自己申告・最後の1行だけの出力・「直したはず」は根拠になりません。" \
      "implement-${phase// /_}"
    if ! "$BL" gates --phase "$phase" > "$FDIR/logs/gates-${phase// /_}.txt" 2>&1; then
      escalate "『$phase』の実装がゲートを通らないまま止まりました（Stop hook の差し戻し上限に達した可能性）。詳細: $FDIR/logs/gates-${phase// /_}.txt"
    fi
  done < <("$BL" ctl phases --open)
  "$BL" ctl phase --clear
fi
"$BL" gates > "$FDIR/logs/gates-final.txt" 2>&1 \
  || escalate "最終の機械チェックが通りません。詳細: $FDIR/logs/gates-final.txt"
say "機械チェック: すべて通過"

# ---- 段階3: 観点別の敵対的レビュー ------------------------------------------
SCHEMA=$(cat "$PLUGIN_ROOT/loop/schemas/review.schema.json")
start_round=$("$BL" ctl next-round)
for ((round = start_round; round <= start_round + MAX_ROUNDS - 1; round++)); do
  RD=$FDIR/round-$round
  "$BL" ctl prepare-round "$round" > /dev/null
  prev=""
  [ "$round" -gt 1 ] && prev="prev_round_dir: $FDIR/round-$((round - 1))"
  say "レビュー ラウンド$round（$PERSPECTIVES）"
  for p in ${PERSPECTIVES//,/ }; do
    (
      LOOP_ROLE=reviewer "$CLAUDE" -p "spec_dir: $SPEC_DIR
round_dir: $RD
$prev
あなたの観点で今回の差分をレビューし、JSON だけを返してください。" \
        "${EXTRA[@]}" --agent "best-loop:review-$p" --json-schema "$SCHEMA" --output-format json \
        --permission-mode dontAsk \
        --allowedTools Read Grep Glob "Bash(python3 -c:*)" "Bash(python3 -m unittest:*)" \
        "Bash(git diff:*)" "Bash(git show:*)" "Bash(git log:*)" "Bash(best-loop score:*)" \
        > "$RD/$p.raw.json" 2> "$RD/$p.err" || true
      "$BL" ctl extract "$RD/$p.raw.json" "$RD/$p.json" || true
    ) &
  done
  wait

  set +e
  "$BL" judge --feature "$FEATURE" --round "$round" --spec-dir "$SPEC_DIR" \
    --perspectives "$PERSPECTIVES" --max-rounds $((start_round + MAX_ROUNDS - 1)) \
    > "$FDIR/logs/judge-$round.txt"
  rc=$?
  set -e
  case $rc in
    0)
      say "PASS（ラウンド$round）"
      break
      ;;
    20) escalate "$(cat "$RD/summary.md")" ;;
    10)
      say "FIX: $(grep -c '"key"' "$RD/to-fix.json") 件を実装役に戻す"
      implementer "$RD/to-fix.json にあるレビューの重大指摘に対応してください。指摘ごとに、直したら fixed、直すべきでないと考えるなら disputed（理由つき）として、$RD/responses.json に [{\"finding\": \"<key>\", \"action\": \"fixed\" または \"disputed\", \"reason\": \"...\"}] の形で書いてください。仕様一式・.best-loop/config.json・変えてはいけないファイル・承認時点のテストは変えません。fixed と書く前に、指摘が示した再現手順（evidence）をもう一度実際に実行し、直った出力を自分で読んで確認してください。直る『はず』という推測や、コンパイルが通っただけでは fixed にしないでください。" \
        "fix-round-$round"
      ;;
    *) escalate "判定役がエラーで終わりました（終了コード $rc）。$FDIR/logs/judge-$round.txt を見てください。" ;;
  esac
done

# ---- 段階4: PR ----------------------------------------------------------
body=$("$BL" ctl pr-body)
say "PR 本文: $body"
if [ "${LOOP_CREATE_PR:-0}" = "1" ]; then
  git add -A -- . ':!.loop'
  git commit -m "$FEATURE: ループ型パイプラインで実装"
  git push -u origin HEAD
  gh pr create --draft --title "$FEATURE" --body-file "$body"
else
  say "PR を作るには: git add -A && git commit -m \"$FEATURE\" && git push -u origin HEAD && gh pr create --draft --title \"$FEATURE\" --body-file $body"
fi
