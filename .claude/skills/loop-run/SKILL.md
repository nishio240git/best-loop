---
name: loop-run
description: 承認済みの Spec Kit 仕様（specs/NNN-xxx）を、実装ループ → 機械チェック → 観点別の敵対的レビュー → 判定 の順に、判定役が PASS か ESCALATE を出すまで回す。対話セッションで /goal と組み合わせて使う。
argument-hint: specs/NNN-xxx
disable-model-invocation: false
---

# ループ型パイプラインを対話で回す

対象の仕様: `$ARGUMENTS`

全体の流れと止まる条件は `docs/pipeline.md`、重大度は `docs/review-severity.md` にあります。
**ループを終えるかどうかはあなたではなく `loop/review_judge.py` が決めます。**

## 0. 開始

```bash
python3 loop/loopctl.py start $ARGUMENTS
```

「承認されていません」と出たら、ここで止めて人に `python3 loop/approve.py $ARGUMENTS` を頼みます。自分で承認してはいけません。

## 1. フェーズごとに実装する

```bash
python3 loop/loopctl.py phases --open
```

出てきたフェーズを上から1つずつ:

1. `python3 loop/loopctl.py phase "<フェーズ>"`
2. `/speckit-implement` の手順で、そのフェーズのタスクだけを実装し、終えたら tasks.md で `[x]` にする
3. `python3 loop/gates.py` を実行し、`[FAIL]` がなくなるまで直す（ターンを終えようとすると Stop hook も同じチェックをかけます）

守ること: spec.md・plan.md は変えない。承認時点からあるテストは消さない・書き換えない（足すのは自由）。
仕様がおかしいと思ったら、実装を止めて人に戻します。

全フェーズが終わったら `python3 loop/loopctl.py phase --clear` を実行し、`python3 loop/gates.py` が全部 OK になるのを確かめます。

## 2. レビューのラウンド

1. 番号を決める: `N=$(python3 loop/loopctl.py next-round)`、差分を用意: `python3 loop/loopctl.py prepare-round $N`
2. サブエージェント `review-spec`・`review-safety`・`review-realtime`・`review-maintainability` を **並列で** 呼ぶ。それぞれに次を渡す:
   - `spec_dir: $ARGUMENTS`
   - `round_dir: .loop/<feature>/round-N`
   - N が2以上なら `prev_round_dir: .loop/<feature>/round-(N-1)`
3. 返ってきた JSON を、手を加えずに `.loop/<feature>/round-N/<観点>.json`（例 `safety.json`）に保存する
4. 判定: `python3 loop/review_judge.py --feature <feature> --round N`。出力（summary）を会話にそのまま貼る

## 3. 判定ごとの動き

- **PASS**: `python3 loop/loopctl.py pr-body` で PR 本文を作り、場所を伝えて終わる。PR は人の確認のあと作る
- **FIX**: `round-N/to-fix.json` の指摘に対応する。直したら `fixed`、直すべきでないと考えたら理由つきで `disputed` として `round-N/responses.json` に `[{"finding": "<key>", "action": "fixed|disputed", "reason": "..."}]` を書く。ゲートを通してから 2 に戻る
- **ESCALATE**: そこで止め、summary の理由を人に伝える。人が `.loop/<feature>/waivers.json` で指摘を受け入れるか、方針を決めるまで再開しない

最後に `python3 loop/loopctl.py stop` を実行します。

## /goal と組み合わせる

```text
/goal /loop-run specs/001-xxx の手順に従い、loop/review_judge.py の判定（PASS か ESCALATE）が会話に貼られている
```
