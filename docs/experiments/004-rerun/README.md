# 実験1：004 の再走（同じ指摘が直らないときの3つの手を確かめる）

Doc「best-loopを公知の研究・実務と突き合わせる」の実験1です。12/29 の基準値取りで、
004（横から押されても倒れない）は isfinite ガードの3か所コピペが3ラウンド直らず ESCALATE、出力トークンは約49万でした。
同じ課題を、3つの手（機械チェックへの昇格・場所と直し方つきの指摘・作り直し）を入れた版で走らせて比べます。

| 条件 | best-loop | 回数 |
| :- | :- | :- |
| 現行版 | `quality-prep`（PR #4） | 1回（12/29 とは開始状態が違うので、同じ開始状態で取り直す） |
| 改良版 | `repeat-findings`（この PR） | 2回 |

採用の条件（Doc より）: 改良版が2回とも PASS、または現行版より少ないトークンで人へ回す。

## 開始状態について

12/29 は 002・003 の実装がコミットされないまま 004 を回したので、004 のレビューには 002・003 のコードも差分として
入っていました。作り直しは「承認時点から変わったもの」を戻すので、その形のままだと 002・003 の実装まで消えてしまいます。
そこで今回は、unitree-playground PR #4（`go2-tasks-baseline`）の最終版から 004 の分岐だけを外し
（`start.patch`）、002・003 の実装がコミットされた状態から 004 を承認し直して走らせます。
レビューの範囲は 004 の変更だけになるので、12/29 の数字とは直接比べず、同じ開始状態の現行版と比べます。

## 手順（PC shoichi240）

### 0. best-loop の2つの版を別のフォルダに置く（~/best-loop はそのまま）

```bash
git -C ~/best-loop fetch origin
git -C ~/best-loop worktree add ~/best-loop-current origin/quality-prep
git -C ~/best-loop worktree add ~/best-loop-repeat origin/repeat-findings
```

### 1. 開始状態のブランチを作る（unitree-playground）

```bash
cd ~/unitree-playground
git status --short          # 実装まわり（bench/go2_tasks/candidate、specs/）に作業中の変更がないことを確かめる
git fetch origin
git switch -c rerun-004 origin/go2-tasks-baseline
git apply ~/best-loop-repeat/docs/experiments/004-rerun/start.patch
git commit -am "004 再走の開始状態: 002/003 の実装あり、004 は未実装"
```

### 2. 004 を承認し直す（人だけが打つ）

```bash
~/best-loop-repeat/plugins/best-loop/bin/best-loop approve specs/004-go2-push-recovery
# 仕様を読み、「承認しますか？ [y/N]」に y
```

`.loop/004-go2-push-recovery/` が前回の分で残っていたら、先に退避しておきます（同じ名前の記録に混ざるため）:

```bash
mkdir -p ~/loop-results && mv .loop/004-go2-push-recovery ~/loop-results/004-baseline-1229 2>/dev/null || true
```

### 3. 改良版で1回目

```bash
~/best-loop-repeat/plugins/best-loop/bin/best-loop run specs/004-go2-push-recovery 2>&1 | tee ~/loop-results/004-repeat-1.log
~/best-loop-repeat/plugins/best-loop/bin/best-loop ctl usage 004-go2-push-recovery | tee ~/loop-results/004-repeat-1.usage.json
mv .loop/004-go2-push-recovery ~/loop-results/004-repeat-1
git restore --staged --worktree -- bench/go2_tasks/candidate specs/004-go2-push-recovery
git status --short          # 実装の変更が残っていないことを確かめる
```

プラグインはインストールされていなければ自動で `--plugin-dir ~/best-loop-repeat/plugins/best-loop` が付きます
（`run.log` の1行目に出ます）。以前の `LOOP_CLAUDE_ARGS="--plugin-dir ..."` は要りません。

### 4. 改良版で2回目

3 と同じコマンドを、`004-repeat-1` を `004-repeat-2` に変えて実行します。

### 5. 現行版で1回（同じ開始状態）

```bash
LOOP_CLAUDE_ARGS="--plugin-dir $HOME/best-loop-current/plugins/best-loop" \
  ~/best-loop-current/plugins/best-loop/bin/best-loop run specs/004-go2-push-recovery 2>&1 | tee ~/loop-results/004-current-1.log
~/best-loop-repeat/plugins/best-loop/bin/best-loop ctl usage 004-go2-push-recovery | tee ~/loop-results/004-current-1.usage.json
mv .loop/004-go2-push-recovery ~/loop-results/004-current-1
git restore --staged --worktree -- bench/go2_tasks/candidate specs/004-go2-push-recovery
```

（`ctl usage` は記録を読むだけなので、改良版のコマンドで現行版の記録も集計できます）

### 6. 見るもの

各 `~/loop-results/004-*/` の `run.log`、`round-*/summary.md`、`learned-checks.json`（昇格したチェック）、
`rebuilds.json`（作り直し）と `*.usage.json` の `decision`・`rounds`・`output_tokens`。
`ctl usage` はループの中のサブエージェントの分だけで、ループを動かしているセッション自体の分は入りません。

## 費用の目安

改良版は、同じ指摘が3ラウンド続くと作り直してレビューを最大2ラウンド足すので、最悪で5ラウンドになります。
作り直しをせずに比べたいときは `LOOP_MAX_REBUILDS=0`、機械チェックへの昇格だけ外すときは `LOOP_LEARNED_CHECKS=0` です。

## 次（実験2）

レビュー往復の効果を測る「ゲートだけ」の条件は `LOOP_NO_REVIEW=1` で回せます（PR 本文に「レビューなし」と出ます）。
