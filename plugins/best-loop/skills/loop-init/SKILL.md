---
name: loop-init
description: このリポジトリに best-loop（仕様→実装→機械チェック→観点別レビューのループ）を差し込む。.best-loop/config.json に、このリポジトリのビルド・テスト・守るファイル・成績の測り方を書く。人に頼まれたときだけ使う。
argument-hint: "[このリポジトリで回したいチェックや成績の説明]"
disable-model-invocation: true
---

# best-loop をこのリポジトリに差し込む

依頼: $ARGUMENTS

1. `best-loop init` を実行する。`.best-loop/config.json`（雛形）、`.claude/settings.json` の禁止ルール、`.gitignore` ができる
2. リポジトリの README・Makefile・CI 設定を読み、`.best-loop/config.json` を書き換える
   - `gates`: ビルド・リンター・テストなど、終了コード 0 で合格になるコマンド。重いものには `timeout`、ビルドには `"stop_on_fail": true`
     - 変わったファイルだけに回すなら `{changed:*.py}` のように書く（対象がなければ省略される）
     - Python の unittest で「承認時から落ちていたテストは対象外」にしたいなら `{"type": "unittest", "dirs": [...]}`
   - `protect.frozen`: 承認後にエージェントが変えてはいけないファイル（評価用のスクリプト、参照実装、ベンチの入力など）。`dir/` でその下すべて
   - `protect.append_only`: 行を消してはいけないファイル（テスト）
   - `score`（任意）: 成績を測るコマンド `run` と、結果の JSON の場所 `file`、表示する項目 `show`。結果として記録するだけなら `"in_gates": false`。合否にも使うときだけ `thresholds`（例 `{"speedup_p99": {"min": 1.5}}`）を書き、仕様ごとの目標は仕様のディレクトリの `score-target.json` に置く（承認の対象になる）
   - `review.context`: レビュー役に必ず読ませたいファイル（ベンチの説明など）
3. `best-loop gates` を実行して、今の状態で全部通るか（通らないなら何が落ちるか）を確かめ、結果を人に見せる
4. Spec Kit が入っていなければ `specify init --here --integration claude` を勧める（実行は人の了承を得てから）

書いた設定の中身と、`best-loop gates` の結果を人に伝えて終わります。仕様の承認（`best-loop approve`）は人が行うので、実行しません。
