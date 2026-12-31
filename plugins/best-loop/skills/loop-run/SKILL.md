---
name: loop-run
description: 承認済みの Spec Kit 仕様（specs/NNN-xxx）を、実装ループ → 機械チェック → 観点別の敵対的レビュー → 判定 の順に、判定役が PASS か ESCALATE を出すまで回す。対話セッションで /goal と組み合わせて使う。
argument-hint: specs/NNN-xxx
---

# ループ型パイプラインを対話で回す

対象の仕様: `$ARGUMENTS`

全体の流れと止まる条件は `${CLAUDE_PLUGIN_ROOT}/docs/pipeline.md`、重大度は `${CLAUDE_PLUGIN_ROOT}/docs/review-severity.md` にあります。
このリポジトリで回すチェック・守るファイル・成績の測り方は `.best-loop/config.json` にあります（読むだけ。変えてはいけません）。
**ループを終えるかどうかはあなたではなく判定役（`best-loop judge`）が決めます。**

`best-loop` はこのプラグインのコマンドで、Bash からそのまま呼べます。見つからなければ `${CLAUDE_PLUGIN_ROOT}/bin/best-loop` を使います。

## 0. 開始

```bash
best-loop ctl start $ARGUMENTS
```

「承認されていません」と出たら、ここで止めて人に `best-loop approve $ARGUMENTS` を頼みます。自分で承認してはいけません。

「承認時点から変わっているファイルがあります」と出たら、ここで止めて人に伝えます（別の仕様の変更がレビューに混ざるため）。
自分でコミットしたり、変更を戻したり、`LOOP_DIRTY_START=exclude` を付けたりしてはいけません。どうするかは人が決めます。
前回の実行の続きなら `best-loop ctl start $ARGUMENTS --resume` です。

## 1. フェーズごとに実装する

```bash
best-loop ctl phases --open
```

出てきたフェーズを上から1つずつ:

1. `best-loop ctl phase "<フェーズ>"`
2. `/speckit-implement` の手順で、そのフェーズのタスクだけを実装し、終えたら tasks.md で `[x]` にする
3. `best-loop gates` を実行し、`[FAIL]` がなくなるまで直す（ターンを終えようとすると Stop hook も同じチェックをかけます）

守ること: 仕様一式（spec.md・plan.md・score-target.json など。tasks.md はチェックだけ変えてよい）、`.best-loop/config.json`、
そこで `protect.frozen` に挙げたファイルは変えない。`protect.append_only` のファイル（テストなど）は足すだけ。
仕様がおかしいと思ったら、実装を止めて人に戻します。

全フェーズが終わったら `best-loop ctl phase --clear` を実行し、`best-loop gates` が全部 OK になるのを確かめます。

## 2. レビューのラウンド

1. 番号を決める: `N=$(best-loop ctl next-round)`、差分を用意: `best-loop ctl prepare-round $N`
2. `best-loop ctl review-settings` で観点を確かめ、サブエージェント `best-loop:review-<観点>`（既定は spec・safety・realtime・maintainability）を **並列で** 呼ぶ。それぞれに次を渡す:
   - `spec_dir: $ARGUMENTS`
   - `round_dir: .loop/<feature>/round-N`
   - N が2以上なら `prev_round_dir: .loop/<feature>/round-(N-1)`
3. 返ってきた JSON を、手を加えずに `.loop/<feature>/round-N/<観点>.json`（例 `safety.json`）に保存する
4. 判定: `best-loop judge --feature <feature> --round N`。出力（summary）を会話にそのまま貼る

## 3. 判定ごとの動き

- **PASS**: `best-loop ctl pr-body` で PR 本文を作り、場所を伝えて終わる。PR は人の確認のあと作る
- **FIX**: `round-N/to-fix.json` の指摘に対応する。直したら `fixed`、直すべきでないと考えたら理由つきで `disputed` として `round-N/responses.json` に `[{"finding": "<key>", "action": "fixed|disputed", "reason": "..."}]` を書く。ゲートを通してから 2 に戻る
- **REBUILD**: 修理をやめて作り直す。`best-loop ctl rebuild --round N` で実装を承認時点に戻し（前の試みは `.loop/<feature>/attempts/` に残る）、`round-N/rebuild.md` を読んでから 1 に戻ってフェーズの実装をやり直す。前の実装をそのまま戻してはいけない
- FIX のとき、実装役への指摘は `round-N/to-fix.md`（場所と直し方つき）が読みやすい。レビュー役が同じ指摘に付けた `check` は、判定役が機械チェックに昇格すると `best-loop gates` に `learned-*` として出る
- **ESCALATE**: そこで止め、summary の理由を人に伝える。人が `.loop/<feature>/waivers.json` で指摘を受け入れるか、方針を決めるまで再開しない

最後に `best-loop ctl stop` を実行します。

## /goal と組み合わせる

```text
/goal /best-loop:loop-run specs/001-xxx の手順に従い、best-loop judge の判定（PASS か ESCALATE）が会話に貼られている
```
