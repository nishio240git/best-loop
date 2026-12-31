#!/bin/bash
# 承認済みの仕様から「実装ループ → 観点別レビュー → 判定 → PR 本文」までを回す（ヘッドレス）。
#
#   best-loop run specs/001-xxx            # 最初から
#   best-loop run specs/001-xxx --review   # 実装を飛ばし、レビューの次のラウンドから
#
# 差し込んだ側のリポジトリ（プロジェクト）の中で実行する。先に人が仕様を承認しておく（best-loop approve）。
# 終了コード 0 = PASS（PR 本文ができた） / 20 = ESCALATE（人の判断が必要） / それ以外 = エラー
#
# 同じ重大指摘が直らないとき（docs/pipeline.md「同じ指摘が直らないとき」）:
#   2ラウンド続いたら指摘の check を機械チェックに昇格し、修理が2回効かなければ承認時点から作り直す（既定1回）
#
# 環境変数
#   LOOP_PERSPECTIVES      レビュー観点（既定は .best-loop/config.json の review.perspectives）
#   LOOP_MAX_ROUNDS        レビューの上限ラウンド（既定は設定の review.max_rounds、なければ 3。作り直しのたびに増える）
#   LOOP_PERMISSION_MODE   実装役の権限モード（既定 auto）
#   LOOP_PLUGIN            プラグインの読み込み方: auto（既定。インストールされていなければ --plugin-dir で
#                          このプラグインを読む）/ dir（常に --plugin-dir）/ installed（何も足さない）
#   LOOP_CLAUDE_ARGS       claude に足す引数（ここに --plugin-dir があれば LOOP_PLUGIN は何もしない）
#   LOOP_DIRTY_START       開始時に承認時点から変わったファイルがあるとき: stop（既定。始めない）/
#                          exclude（開始時点の状態を記録し、そこからの変更だけをレビューする）
#   LOOP_NO_REVIEW=1       レビューを回さず、機械チェックが通ったら PASS（「ゲートだけ」の比較条件）
#   LOOP_MAX_REBUILDS      作り直しの上限（既定は設定の review.max_rebuilds、なければ 1。0 で以前の動き）
#   LOOP_LEARNED_CHECKS=0  指摘を機械チェックに昇格しない（以前の動き）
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
mkdir -p "$FDIR/logs"

say() { echo "[loop] $*" | tee -a "$FDIR/run.log"; }

# レビュー役（--agent best-loop:review-*）も実装役の hook もプラグインがないと動かないので、
# インストールされていなければこのプラグインを --plugin-dir で読み込む
PLUGIN_ARGS_STR=$("$BL" ctl plugin-args 2> "$FDIR/logs/plugin.txt") \
  || { cat "$FDIR/logs/plugin.txt" >&2; exit 2; }
say "$(cat "$FDIR/logs/plugin.txt")"
eval "PLUGIN_ARGS=($PLUGIN_ARGS_STR)"
# shellcheck disable=SC2206
EXTRA=(${LOOP_CLAUDE_ARGS:-} "${PLUGIN_ARGS[@]}")
NO_REVIEW=${LOOP_NO_REVIEW:-0}
rm -f "$FDIR/no-review"
if [ "$NO_REVIEW" != "1" ]; then
  LOOP_PERSPECTIVES=$PERSPECTIVES "$BL" ctl check-agents
fi

# 開始時点の状態を記録する（レビューに渡すのは、ここからの変更だけ。docs/pipeline.md「レビューの範囲」）
if [ "$MODE" = "--review" ]; then
  "$BL" ctl start "$SPEC_DIR" --resume
else
  "$BL" ctl start "$SPEC_DIR"
fi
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
IMPLEMENT_RULES="$SPEC_DIR の仕様一式（tasks.md のチェック以外）、.best-loop/config.json と、そこで変えてはいけないとされたファイル、承認時点からあるテストは変えません。機械チェックは best-loop gates で確かめられます。タスクを [x] にする前に、実際に best-loop gates（または該当コマンド）を実行し、その生の出力を自分で読んで確認してください。実行結果の自己申告・最後の1行だけの出力・「直したはず」は根拠になりません。"

implement_phases() { # $1 = 依頼文に足すこと（作り直しのとき）, $2 = ログ名の接尾辞
  local note=${1:-} suffix=${2:-}
  while read -r phase; do
    [ -z "$phase" ] && continue
    say "実装: $phase${suffix:+（$suffix）}"
    "$BL" ctl phase "$phase"
    implementer "/speckit-implement $SPEC_DIR/tasks.md のうち『$phase』のタスクだけを実装し、終えたタスクを [x] にしてください。ほかのフェーズには手を付けないでください。$IMPLEMENT_RULES$note" \
      "implement-${phase// /_}$suffix"
    if ! "$BL" gates --phase "$phase" > "$FDIR/logs/gates-${phase// /_}$suffix.txt" 2>&1; then
      escalate "『$phase』の実装がゲートを通らないまま止まりました（Stop hook の差し戻し上限に達した可能性）。詳細: $FDIR/logs/gates-${phase// /_}$suffix.txt"
    fi
  done < <("$BL" ctl phases --open)
  "$BL" ctl phase --clear
  "$BL" gates > "$FDIR/logs/gates-final$suffix.txt" 2>&1 \
    || escalate "最終の機械チェックが通りません。詳細: $FDIR/logs/gates-final$suffix.txt"
  say "機械チェック: すべて通過"
}

# 修理をやめて、承認時点から作り直す（$1 = ラウンド, $2 = 理由）
rebuild() {
  local rd=$FDIR/round-$1
  if [ ! -s "$rd/rebuild.md" ]; then
    { echo "# 作り直し（ラウンド$1）"; echo; echo "$2"; echo; cat "$rd/to-fix.md" 2> /dev/null || true; } > "$rd/rebuild.md"
  fi
  say "作り直し: $2"
  "$BL" ctl rebuild --round "$1" | tee -a "$FDIR/run.log" \
    || escalate "作り直せませんでした（$2）。$FDIR/run.log を見てください。"
  local n
  n=$(python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1]))))' "$FDIR/rebuilds.json")
  implement_phases " これは作り直しです。前の実装は修理を重ねても重大な指摘が直らなかったので、開始時点に戻しました。まず $rd/rebuild.md を読み、そこにある指摘が最初から出ない形で、仕様から組み立て直してください。前の実装は $FDIR/attempts/attempt-$n/ に残してあります（参考に読むのは構いませんが、そのまま戻さないでください）。指摘から作った機械チェックがあれば best-loop gates に入っています。" "-rebuild$n"
}

if [ "$MODE" != "--review" ]; then
  implement_phases
else
  "$BL" gates > "$FDIR/logs/gates-final.txt" 2>&1 \
    || escalate "最終の機械チェックが通りません。詳細: $FDIR/logs/gates-final.txt"
  say "機械チェック: すべて通過"
fi

if [ "$NO_REVIEW" = "1" ]; then
  touch "$FDIR/no-review"
  say "レビューなし（LOOP_NO_REVIEW=1）: 機械チェックが通ったので PASS"
fi

# ---- 段階3: 観点別の敵対的レビュー ------------------------------------------
SCHEMA=$(cat "$PLUGIN_ROOT/loop/schemas/review.schema.json")
start_round=$("$BL" ctl next-round)
LIMIT=$((start_round + MAX_ROUNDS - 1))
CAP=$((LIMIT + 20)) # 判定役が上限を決める。これは判定役が壊れたときの安全網
round=$start_round
while [ "$NO_REVIEW" != "1" ]; do
  [ "$round" -gt "$CAP" ] && escalate "安全網: ラウンドが $CAP を超えました（判定役が止めなかった）"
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
あなたの観点で今回の差分をレビューし、JSON だけを返してください。重大な指摘には場所（locations）と直し方（fix）を具体的に書いてください。前ラウンドと同じ指摘を出すときは repeats に前ラウンドの key を入れ、問題が残っている間は落ちるコマンドを check に書いてください。" \
        "${EXTRA[@]}" --agent "best-loop:review-$p" --json-schema "$SCHEMA" --output-format json \
        --permission-mode dontAsk \
        --allowedTools Read Grep Glob "Bash(python3 -c:*)" "Bash(python3 -m unittest:*)" \
        "Bash(git diff:*)" "Bash(git show:*)" "Bash(git log:*)" "Bash(grep:*)" "Bash(best-loop score:*)" \
        > "$RD/$p.raw.json" 2> "$RD/$p.err" < /dev/null || true
      "$BL" ctl extract "$RD/$p.raw.json" "$RD/$p.json" || true
    ) &
  done
  wait

  set +e
  "$BL" judge --feature "$FEATURE" --round "$round" --spec-dir "$SPEC_DIR" \
    --perspectives "$PERSPECTIVES" --max-rounds "$LIMIT" \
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
      grep -q 'learned-' "$RD/summary.md" && say "機械チェックに昇格: $(grep -o 'learned-[A-Za-z0-9_-]*' "$RD/summary.md" | sort -u | tr '\n' ' ')"
      implementer "$RD/to-fix.md にあるレビューの重大指摘（場所と直し方つき。同じ内容を $RD/to-fix.json にも置いてあります）に対応してください。指摘ごとに、直したら fixed、直すべきでないと考えるなら disputed（理由つき）として、$RD/responses.json に [{\"finding\": \"<key>\", \"action\": \"fixed\" または \"disputed\", \"reason\": \"...\"}] の形で書いてください。仕様一式・.best-loop/config.json・変えてはいけないファイル・承認時点のテストは変えません。fixed と書く前に、指摘が示した再現手順（evidence）と、あれば機械チェック（check）をもう一度実際に実行し、直った出力を自分で読んで確認してください。直る『はず』という推測や、コンパイルが通っただけでは fixed にしないでください。" \
        "fix-round-$round"
      if ! "$BL" gates > "$FDIR/logs/gates-after-fix-$round.txt" 2>&1; then
        if [ "$("$BL" ctl rebuilds-left)" -gt 0 ]; then
          rebuild "$round" "ラウンド$round の修理のあと、機械チェックが通らないまま止まりました（$FDIR/logs/gates-after-fix-$round.txt）"
        else
          escalate "ラウンド$round の修理のあと、機械チェックが通りません。詳細: $FDIR/logs/gates-after-fix-$round.txt"
        fi
      fi
      ;;
    30) rebuild "$round" "$(grep '^- 作り直し' "$RD/summary.md" | head -3 | sed 's/^- //')" ;;
    *) escalate "判定役がエラーで終わりました（終了コード $rc）。$FDIR/logs/judge-$round.txt を見てください。" ;;
  esac
  round=$((round + 1))
done

# ---- 段階4: PR ----------------------------------------------------------
body=$("$BL" ctl pr-body)
say "PR 本文: $body"
if [ "${LOOP_CREATE_PR:-0}" = "1" ]; then
  # 既定ブランチ（main など）に直接コミット・push しない
  branch=$(git rev-parse --abbrev-ref HEAD)
  default=$(git symbolic-ref --quiet --short refs/remotes/origin/HEAD 2> /dev/null | sed 's#^origin/##' || true)
  if [ "$branch" = "HEAD" ] || [ "$branch" = "main" ] || [ "$branch" = "master" ] || [ "$branch" = "${default:-main}" ]; then
    say "いまのブランチ（$branch）は既定ブランチか detached なので、コミット・push・PR 作成はしません。作業用のブランチを切ってからやり直してください。"
    exit 0
  fi
  git add -A -- . ':!.loop'
  git commit -m "$FEATURE: ループ型パイプラインで実装"
  git push -u origin HEAD
  gh pr create --draft --title "$FEATURE" --body-file "$body"
else
  say "PR を作るには: git add -A && git commit -m \"$FEATURE\" && git push -u origin HEAD && gh pr create --draft --title \"$FEATURE\" --body-file $body"
fi
