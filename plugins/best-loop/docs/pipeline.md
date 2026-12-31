# 仕様から完成までのループ型開発パイプライン

Spec Kit で仕様を決め、実装を機械チェックで締め、品質観点ごとの敵対的レビューで仕上げるループです。
**人が見るのは入口（仕様の承認）と出口（PR のマージ）と、例外のときだけ**。ループの途中では人を待たせません。

## 流れ

図（Mermaid。GitHub でそのまま表示される）は [pipeline-diagram.md](pipeline-diagram.md) にあります：全体の流れ、判定役の決め方、機械チェックの中身、エージェントにさせないこと。

```text
 人                     エージェント（Claude Code）                      仕組み
 ──                     ─────────────────────────                      ──────
 依頼 ─────▶ 1. 仕様   /speckit-specify → (clarify) → /speckit-plan
                       → /speckit-tasks → (/speckit-analyze)
 ◀────────  spec.md / plan.md / tasks.md
 関門1：承認 best-loop approve specs/NNN  ────────────────────────▶ approval.json をコミット（= base）
                                                                       既知の失敗テストを記録
            2. 実装    tasks.md のフェーズごとに /speckit-implement
                       止まろうとするたび ─────────────────────────▶ Stop hook → best-loop gates
                       ◀── [FAIL] があれば差し戻し                       ruff / ruff format / mypy /
                                                                       compileall / unittest /
                                                                       仕様が無改変 / テストを削っていない /
                                                                       フェーズのタスクがすべて [x]
            3. レビュー 観点別のレビュー役（サブエージェント）を並列に
                       spec / safety / realtime / maintainability (+security)
                       → 指摘を JSON で ─────────────────────────▶ best-loop judge が判定
                       ◀── FIX：重大な指摘だけ実装役へ（直す or 反論）
 ◀────────  ESCALATE：人の判断（意見が割れた・直らない・上限）
            4. PR      PASS → PR 本文（経過と持ち越した軽い指摘つき）
 関門2：マージ
```

## 止まる条件

ループを終えるかどうかは LLM ではなく `best-loop judge`（`loop/review_judge.py`、決定的なコード）が決めます。

| 段階 | 次へ進む | 差し戻す | 人に回す |
| :- | :- | :- | :- |
| 実装 | ゲートが全部 OK | Stop hook が [FAIL] を返す（連続8回で Claude Code が打ち切り） | 打ち切られたままゲートが通らない |
| レビュー | 重大（blocker/major）がゼロ | 重大がある → FIX（2ラウンド続いた指摘は機械チェックに昇格） | 反論された指摘の再提出／同じ指摘が3ラウンド（作り直しを使い切ったあと）／重大の数が減らない／上限ラウンド（既定3、作り直しのたびに+2）／レビュー結果が読めない |
| 作り直し | 承認時点から実装し直してゲートが通る → レビューへ | — | 承認後にコミットがあって戻せない／作り直しの上限（既定1回） |

### レビュー役が終わらなくなる問題への対策

- **重大度の定義**（[review-severity.md](review-severity.md)）：blocker/major には再現する入力か違反した仕様の行（evidence）が必須。ないものは判定役が自動で minor に下げる
- **戻すのは重大だけ**：minor/nit は直させず、PR に「持ち越し」として載せる
- **範囲を差分に限る**：差分の外への指摘は「範囲外（別件）」として記録だけ
- **繰り返しの検出**：同じファイルで似たタイトルの指摘を同じものとみなし、続いたラウンド数を数える
- **反論の仕組み**：実装役は直す代わりに理由つきで反論できる。反論された指摘をレビュー役が再び出したら、意見が割れたとして人へ
- **上限回数**：既定3ラウンド（`LOOP_MAX_ROUNDS`）
- **安全側**：レビュー役の出力が壊れていたら、通さずに人へ

## レビューの範囲（課題ごとに差分を分ける）

レビュー役に渡す差分（`round-N/diff.patch`・`changed-files.txt`）は、**その仕様の実行を始めた時点からの変更だけ**です。
承認時点から比べると、承認より前から作業ツリーにあった別の仕様の未コミットの変更や、作業と関係のない未追跡
ファイルまでレビューに入ってしまうためです（12/29 の基準値取りでは 004 のレビューに 002・003 の変更が混ざり、
12/31 に 002・003 をコミットしてから回し直すと、現行版でも1ラウンドで PASS しました）。

`best-loop ctl start`（`best-loop run` の最初）が開始時点の状態を `.loop/<feature>/start.json` に記録します。

| 開始時の状態 | 既定（`stop`） | `LOOP_DIRTY_START=exclude`（または設定の `review.dirty_start`） |
| :- | :- | :- |
| 承認時点から何も変わっていない（ふつう） | 開始。差分は承認時点から（以前と同じ） | 同じ |
| 承認時点から変わった追跡ファイルがある（別の仕様の未コミットの変更、承認後のコミット） | **始めない**。ファイルを並べ、どうするか（コミットして承認し直す／前回の続きなら `--review`／`exclude`）を出す | 開始時点の中身をスナップショット（`refs/best-loop/start/<feature>`、push しない）に記録し、レビューにはそこからの変更だけを渡す |
| 未追跡ファイルがある | 開始。開始時点からあったものはレビューに入れない | 同じ |

- 既定を `stop` にしたのは、混ざったまま回すと気づけないからです。仕様ごとにコミットしてから次の仕様を承認するのが決まりで、`exclude` はその例外です
- `best-loop run ... --review`（続きから）は最初の開始時点の記録を使います（前回の実行の変更は自分の変更として扱う）。記録のない以前の実行の続きは、以前どおり承認時点から比べます
- 作り直し（REBUILD）は開始時点に戻します。`exclude` で除いた別の仕様の変更は消さず、開始時点の中身（未コミットのまま）に戻します。開始のあとにコミットがあれば作り直さず人に回します
- 機械チェック（`{changed:...}`、frozen の確認など）は、以前どおり承認時点から比べます。変わるのはレビューの範囲と作り直しだけです
- 開始時点からあった未追跡のディレクトリの中に新しく作ったファイルは、新しい変更として見えません（`git ls-files --directory` でまとめて記録するため）

## 同じ指摘が直らないとき（3つの手）

12/29 の基準値取りの 004 では、同じ種類の指摘（ガードの3か所コピペ）が3ラウンド直らず、出力トークンはほかの課題の
約2.7倍でした。公知の研究（Huang 2023、Tyen 2023、Olausson 2023、SWE-agent 2024。Doc「best-loopを公知の研究・実務と
突き合わせる」）から、次の3つを入れています。

| 手 | いつ | 何をする | 根拠 |
| :- | :- | :- | :- |
| 1. 指摘を機械チェックにする | 同じ重大指摘が2ラウンド続き（`review.promote_after`）、指摘に `check` がある | 判定役が `check` を実行し、いま落ちることを確かめてから `.loop/<feature>/learned-checks.json` に足す。以後 `best-loop gates`（Stop hook を含む）が `learned-*` として毎回回す | 外からの信号がないと自己修正は効かない／言葉より落ちるチェックの方が直る |
| 2. 場所と直し方を渡す | 毎ラウンド | レビュー役は `locations`（全部の場所）と `fix`（具体的な直し方）を書き、同じ指摘には `repeats`（前ラウンドの key）を付ける。判定役は実装役に `round-N/to-fix.md` として渡す | 間違いを見つけるのは難しいが、場所が分かれば直せる |
| 3. 修理をやめて作り直す | 同じ重大指摘が3ラウンド続いた（修理が2回効かなかった、`review.rebuild_after`）、または修理のあとゲートが通らない | 実装を開始時点に戻し（前の試みは `.loop/<feature>/attempts/attempt-N/` に保存）、`round-N/rebuild.md`（直らなかった指摘）を読ませてフェーズの実装からやり直す。既定1回（`review.max_rebuilds`）。学んだチェックは残る | 修理を重ねるより最初からやり直す方が効くことが多い／失敗が続くほど立ち直れない |

作り直しで戻すのは「開始時点から変わった追跡ファイル」と「開始時点にはなかった未追跡ファイル」だけです
（開始時点の状態は `.loop/<feature>/start.json` に記録します。「レビューの範囲」）。
開始のあとにコミットがあると、どこまで戻すべきか決められないので作り直さず人に回します。

`learned-checks.json`・`rebuilds.json`・`waivers.json` は判定役と人が書く記録で、パイプライン中はエージェントが
書き換えられません（PreToolUse hook。シェルからの書き換えも主なものは拒否するが完全ではない）。

### 比べるための切り替え（環境変数）

設定ファイルは承認時点で凍結されるので、同じ仕様で条件だけ変えて比べたいときは環境変数を使います。

| 環境変数 | 効果 |
| :- | :- |
| `LOOP_NO_REVIEW=1` | レビューを回さず、機械チェックが通ったら PASS（「ゲートだけ」の条件。PR 本文に明記される） |
| `LOOP_MAX_REBUILDS=0` | 作り直さない（以前の動き） |
| `LOOP_LEARNED_CHECKS=0` | 指摘を機械チェックに昇格しない（以前の動き） |
| `LOOP_DIRTY_START=exclude` | 開始時に承認時点から変わったファイルがあっても始め、レビューからは除く（「レビューの範囲」） |

## プラグインの読み込み

レビュー役（`--agent best-loop:review-*`）も実装役の Stop hook・PreToolUse hook も、プラグインが読み込まれていないと
動きません。`best-loop run` は最初に `claude plugin list --json` を見て、best-loop が有効になっていなければ
このプラグイン（`best-loop run` を呼んだクローンの `plugins/best-loop`）を `--plugin-dir` で読み込みます
（`LOOP_PLUGIN=auto`、既定）。インストール版が有効なら何も足しません（両方だと二重に読み込まれるため）。
インストール版の場所がこのクローンと違うときは `run.log` にその旨を書きます。

| `LOOP_PLUGIN` | 動き |
| :- | :- |
| `auto`（既定） | インストール版が有効ならそれ、なければ `--plugin-dir` |
| `dir` | 常に `--plugin-dir`（インストール版は無効にしておく） |
| `installed` | 何も足さない（以前の動き） |

`LOOP_CLAUDE_ARGS` に `--plugin-dir` があれば、`LOOP_PLUGIN` は何もしません（以前の回避策はそのまま使えます）。
ループの前に、観点ごとのレビュー役（`agents/review-<観点>.md`）があるかも確かめます。

## エージェントにさせない3つのこと（PreToolUse hook）

LLM の判断に頼らず、ツール実行そのものを拒否する層を Stop hook とは別に持っています（`hooks/guard.sh` → `loop/guard.py`）。

| 拒否すること | いつ | 理由 |
| :- | :- | :- |
| `best-loop approve` の実行（`bin/best-loop` 経由・`approve.py`/`cli.py` への直接呼び出しのどちらも） | 常に | 仕様の承認は人がターミナルから打つ前提。`permissions.deny`（`best-loop init` が足す）はプロジェクト設定なので外せてしまうが、hook はプラグイン側に固定される |
| `protect.frozen`（+組み込み）のパスへの Edit/Write、同じパスへの `git checkout`/`git restore` | パイプライン実行中（`.loop/state.json` がある間）だけ | frozen は「承認後に変えてはいけない」ための仕組み。`git checkout`/`git restore` は Edit を経由せず中身をすり替えられるので同じ扱いにする。実行中でなければ普段の対話を妨げないよう許可する |
| ループの開始（`best-loop ctl start` → `run.sh` の最初の一歩） | frozen なパスが承認時点からすでに変わっているとき | 承認とループ開始の間に frozen が壊れていたら、そのまま回しても気づけない。`gate_frozen` で事前に確かめ、ダメなら理由を出して始めない |

もう一つ、ループそのものの判定にも機械チェックを足しています: `best-loop judge`（最終判定）は、重大な指摘がゼロでも
`tasks.md` に未完了のタスクが残っていれば PASS にせず ESCALATE します。フェーズの実装役が何らかの理由で
一部のフェーズを呼ばれないまま終わっても（run.sh のバグ、早期終了など）、レビューが通ったからと黙って PASS しないための安全網です。

## interrogate / prove it works（任意）

[pstack](https://github.com/michael-denyer/pstack-claude)（Lauren Tan の pstack の Claude Code 移植、MIT）の
2つの考え方を、hook ではなくプロンプト・エージェントとして取り入れています（pstack 自体を実行はしません。
考え方だけを best-loop の形に合わせて書き直したものです）:

- **`agents/review-interrogate.md`**：観点を決めない敵対的レビュー役。`review.perspectives` に `"interrogate"` を
  足すと、ほかの観点（保守性・仕様適合・安全・リアルタイム性）と並列に動く。指摘は実際にコマンドを実行して
  得た結果のときだけ出す（pstack の `interrogate` スキルに相当）
- **実装役への指示**（`run.sh` の実装・FIX の依頼文）：タスクを `[x]` にする・`fixed` と書く前に、実際に
  コマンドを実行してその出力を読むよう指示を足した（pstack の `principle-prove-it-works` に相当）。
  自己申告や末尾だけの出力は根拠にしない

## 人が入る3か所

1. **仕様の承認（入口）**：`best-loop approve` は人が実行する（`.claude/settings.json` でエージェントには禁止）。承認後に仕様一式（tasks.md のチェック以外）を変えるとゲートが落ちる。成績の計測があれば承認時点の成績も記録する
2. **PR のマージ（出口）**：ループは PR 本文までを作る。`LOOP_CREATE_PR=1` で draft PR まで作る
3. **例外（ESCALATE）**：`.loop/<feature>/escalation.md` に理由が出る。指摘を受け入れるなら `.loop/<feature>/waivers.json` に書いて（エージェントには禁止）`best-loop run specs/NNN --review` で再開

## 使い方

```bash
# 準備（リポジトリごとに最初の1回）
best-loop init                 # .best-loop/config.json の雛形と権限の設定を置く → gates などを書き換える
specify init --here --integration claude   # Spec Kit（入っていなければ）

# 1. 仕様（Claude Code の対話で）
#    /speckit-specify <作りたいもの>  → /speckit-plan → /speckit-tasks
# 2. 承認（人）
best-loop approve specs/001-xxx
# 3〜4. ループ（ヘッドレスで一気に）
best-loop run specs/001-xxx
#    または対話で:  /goal /best-loop:loop-run specs/001-xxx の手順に従い、best-loop judge の判定（PASS か ESCALATE）が会話に貼られている
```

`best-loop` はプラグインの `bin/best-loop`。プラグインを有効にした Claude Code の中では PATH に入る。
ターミナルからは `<best-loop を clone した場所>/plugins/best-loop/bin/best-loop` を呼ぶか、その `bin/` を PATH に足す。

## リポジトリごとの設定（.best-loop/config.json）

| キー | 中身 |
| :- | :- |
| `gates` | 機械チェックの並び。`{"name", "run", "timeout", "stop_on_fail", "hint"}` はシェルで実行し、終了コード 0 で合格。`run` の `{changed:*.py}` は承認時点から変わったファイルに置き換わる（なければ省略）。`{"type": "unittest", "dirs", "top"}` は Python の unittest（承認時から落ちていたテストは対象外） |
| `protect.frozen` | 承認後に変えてはいけないファイル（評価スクリプト、参照実装など）。`.best-loop/` と `.claude/settings.json` は常に含まれる |
| `protect.append_only` | 承認時点の行を消してはいけないファイル（テスト） |
| `score` | 成績。`run` で測り、`file`（なければ標準出力の最後の行）の JSON を `.loop/<feature>/scores.jsonl` に記録する。`show` は表示する項目。`thresholds` を書くと合否にも使う（`{"key": {"min": x}}`・`{"max": x}`・`{"equals": v}`。仕様のディレクトリの `score-target.json` が重なる）。`"in_gates": false` にすると Stop hook では測らず、承認時とレビューの前に記録だけする（成績を目的にせず、結果として見たいとき） |
| `review` | `perspectives`（観点。既定は `spec`/`safety`/`realtime`/`maintainability`。任意で `interrogate` を足せる）、`max_rounds`（上限）、`context`（レビュー役に必ず読ませるファイル）、`promote_after`（既定2）、`rebuild_after`（既定2）、`max_rebuilds`（既定1）、`rounds_after_rebuild`（既定2）、`learned_checks`（既定 true）、`dirty_start`（`stop` 既定／`exclude`） |
| `python` | unittest ゲートで使う Python（既定はプロジェクトの `.venv`、なければ best-loop を動かしている Python） |

## ファイル（プラグイン）

| パス | 役割 |
| :- | :- |
| `hooks/stop-gate.sh` | Stop hook。パイプライン中（`.loop/state.json` がある）だけ `best-loop gates` を回す |
| `hooks/guard.sh` + `loop/guard.py` | PreToolUse hook。`best-loop approve` の自己実行を常に、frozen パスへの Edit/Write・`git checkout`/`git restore` をパイプライン中だけ拒否する |
| `agents/review-*.md` | 観点別のレビュー役（コードは変えない）。`best-loop:review-spec` などの名前で呼ぶ。`review-interrogate.md` は観点を決めない敵対的レビュー役（任意、pstack 由来） |
| `skills/loop-run/` | 対話で回す手順（`/best-loop:loop-run`、/goal と組み合わせる） |
| `skills/loop-init/` | リポジトリへの差し込み（`/best-loop:loop-init`、人が呼んだときだけ） |
| `bin/best-loop` | コマンドの入口 |
| `loop/approve.py` | 関門1（人が実行） |
| `loop/gates.py` | 機械チェックと成績 |
| `loop/review_judge.py` | 判定役（止まる条件） |
| `loop/run.sh` | ヘッドレスのドライバ（`claude -p`、`--agent`、`--json-schema`） |
| `loop/loopctl.py` | 状態、差分の用意、PR 本文などの小物 |
| `.loop/<feature>/`（プロジェクト側） | 実行記録（git には入れない） |

## 限界（今わかっていること）

- 「同じ指摘」の判定は、レビュー役が付ける `repeats` と、ファイルとタイトルの近さ。レビュー役が `repeats` を付け忘れて言い換えると見逃す。見逃しても上限ラウンドと「減らない」検出で止まる
- 機械チェックへの昇格は、レビュー役が正しい `check` を書けたときだけ効く。判定役は「いま落ちる」ことしか確かめられない（直った後に正しく通るかは確かめられない）
- 作り直しは同じモデル・同じ仕様でやり直すので、同じ癖が出ることがある（前の試みと直らなかった指摘を読ませ、学んだチェックで締めることで抑える）
- テストの「弱め」の検出は、承認時点のテスト行の削除だけを見る。assert を残したまま意味を変える書き換えは、仕様適合のレビュー役に頼る
- 承認ファイルや設定の改ざん防止は、エージェントへの権限の禁止（`.claude/settings.json`）、凍結ファイルのゲート、git の履歴による。完全な防止ではない
- 成績のしきい値は計測のぶれの近くに置くと、合否が揺れる。比（参照実装との速度比など）で決めると機械の違いに強い
