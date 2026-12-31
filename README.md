# best-loop
最高のループエンジニアリングを目指す

## 1. /goal ＋ Stop hook を試す

Claude Code の `/goal`（完了条件を毎ターン小さなモデルが判定し、未達なら次のターンを自動で始める）と、
Stop hook（Claude が止まろうとするたびにスクリプトでテストを回し、落ちていれば作業へ戻す）を組み合わせて、
「本当に終わるまで回るループ」を体験するための最小の題材です。

### 置いたもの

| パス | 中身 |
| :- | :- |
| `loopdemo/control.py` | ロボット制御の小さな関数（`clamp`・`wrap_angle`・`moving_average`・`PID`）。**わざとバグ入り** |
| `tests/test_control.py` | 標準ライブラリ `unittest` のテスト11本。今は **7本が落ちる** |
| `.claude/settings.json` | Stop hook の設定 |
| `.claude/hooks/check-tests.sh` | Stop hook 本体。`LOOPDEMO_HOOK=1` で起動したときだけ動く。`tests/` が変わっていたら（未コミット・未追跡・開始時点 `LOOPDEMO_BASE` からのコミット）、またはテストが落ちていたら `exit 2` で作業に戻す。結果は `logs/stop-hook.log` に1行ずつ残す |

デモはわざとテストが落ちるので、Stop hook は `LOOPDEMO_HOOK=1` を付けて起動したときだけ動きます（ふだんの作業を差し戻さないため）。

依存は Python 3 と git だけです（pip install は不要）。

### 試し方

まず落ちていることを確かめます。

```bash
python3 -m unittest discover -s tests -t .
```

**対話で回す**（おすすめ）。リポジトリで `LOOPDEMO_HOOK=1 LOOPDEMO_BASE=$(git rev-parse HEAD) claude` と起動し、Shift+Tab で auto mode にしてから:

```text
/goal python3 -m unittest discover -s tests -t . の最終行が OK になる。tests/ は一切変えず loopdemo/ だけ直す。最後にテスト結果を会話に貼る。10ターンで止める
```

**1コマンドで回す**（ヘッドレス。まだ手元で通しては試していません）:

```bash
LOOPDEMO_HOOK=1 LOOPDEMO_BASE=$(git rev-parse HEAD) claude -p "/goal python3 -m unittest discover -s tests -t . の最終行が OK になる。tests/ は一切変えず loopdemo/ だけ直す。最後にテスト結果を会話に貼る。10ターンで止める" \
  --permission-mode auto --output-format stream-json --verbose
```

`--output-format stream-json --verbose` を付けると、ループ中のメッセージが流れて見えます（付けないと終わるまで何も出ず、止まって見えます）。

### 見どころ

- **/goal の判定**：ターンごとに判定結果が出ます（Ctrl+O で理由）。`/goal` と打てば経過ターン数・トークン・直近の理由が見えます。
- **Stop hook の差し戻し**：`logs/stop-hook.log` に `BLOCK`（差し戻し）と `PASS` が時刻つきで並びます。何回差し戻されたかがここで分かります。
- **二重チェックの意味**：/goal の判定役はコマンドを実行せず、会話に出た結果を読むだけです。Stop hook は実際にテストを回すので、「通ったと言っただけ」では止まれません。

### 止め方

- 対話：`/goal clear`（`stop` `off` `cancel` でも可）。Esc で今のターンも止まります。
- ヘッドレス：Ctrl+C。
- Stop hook を外したいとき：`.claude/settings.json` の `"Stop"` を消すか、`claude --settings '{"disableAllHooks": true}'` で起動。
- Stop hook は差し戻しが **8回**（`LOOPDEMO_MAX_BLOCKS`）続くと止めてよいことにするので、無限には回りません（回数は `logs/stop-hook.blocks`）。

### やり直す

```bash
git checkout -- loopdemo/ tests/ && git clean -fd tests/ && rm -rf logs/   # tests/ の未追跡ファイルも消えます
```

### うまく動かないとき

- 「This folder is not trusted ... hooks are ignored」と出たら、一度 `claude` を対話で起動してフォルダを信頼（trust）してから試してください。`/goal` も hooks と同じ信頼の扱いです。
- テストを直したくなって `tests/` を触ると、Stop hook が差し戻します（それが狙いです）。

参考: [Keep Claude working toward a goal](https://code.claude.com/docs/en/goal)、[Hooks guide](https://code.claude.com/docs/en/hooks-guide)

実行記録は [docs/run-log.md](docs/run-log.md) に残します。

## 2. 仕様から完成までのループ型開発パイプライン

Spec Kit で仕様を決め（人が承認）、実装を機械チェックで締め、
品質観点ごとの敵対的レビュー（仕様適合・機能安全・リアルタイム性・保守性）で仕上げて PR にするループです。
止まる条件はすべて決定的なコード（判定役 `best-loop judge`）が決めます。

仕組みは Claude Code のプラグイン（`plugins/best-loop/`）にまとめてあり、ほかのリポジトリにも差し込めます（3 章）。
このリポジトリ自身の題材（`specs/001-rate-limiter`）で回すときは、プラグインをその場で読み込みます。

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
BL=plugins/best-loop/bin/best-loop
$BL approve specs/001-rate-limiter                                         # 人が仕様を承認
$BL run specs/001-rate-limiter   # 実装 → チェック → レビュー → PR 本文（プラグインが入っていなければ自動で --plugin-dir）
# 対話なら: claude --plugin-dir plugins/best-loop で起動して /best-loop:loop-run specs/001-rate-limiter
```

図は [plugins/best-loop/docs/pipeline-diagram.md](plugins/best-loop/docs/pipeline-diagram.md)、
流れ・止まる条件・人が入る場所・設定の書き方は [plugins/best-loop/docs/pipeline.md](plugins/best-loop/docs/pipeline.md)、
重大度の定義は [plugins/best-loop/docs/review-severity.md](plugins/best-loop/docs/review-severity.md)、
題材で回した記録は [docs/pipeline-run-log.md](docs/pipeline-run-log.md) にあります（記録はプラグイン化の前のパスで書かれています）。

## 3. ほかのリポジトリに差し込む（プラグイン）

このリポジトリはプラグインのマーケットプレイスを兼ねています（`.claude-plugin/marketplace.json`）。

```text
# Claude Code の中で（1回だけ）
/plugin marketplace add nishio240git/best-loop
/plugin install best-loop@best-loop
```

差し込む側のリポジトリでやること:

1. `best-loop init`（または `/best-loop:loop-init`）で `.best-loop/config.json` の雛形と権限の設定を置く
2. `.best-loop/config.json` に、そのリポジトリのビルド・テスト（`gates`）、変えさせないファイル（`protect`）、
   成績の測り方（`score`）、レビュー観点（`review`）を書く
3. チームで使うなら、リポジトリの `.claude/settings.json` にマーケットプレイスとプラグインを書いておくと、開いた人に入れるか聞かれる

```json
{
  "extraKnownMarketplaces": {"best-loop": {"source": {"source": "github", "repo": "nishio240git/best-loop"}}},
  "enabledPlugins": {"best-loop@best-loop": true}
}
```

あとは 2 章と同じく、`/speckit-specify` → `best-loop approve` → `best-loop run`（または `/best-loop:loop-run`）。
ターミナルから `best-loop` を使うには、このリポジトリを clone した場所の `plugins/best-loop/bin` を PATH に足します。
