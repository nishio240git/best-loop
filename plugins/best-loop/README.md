# best-loop プラグイン

仕様（Spec Kit）→ 実装 → 機械チェック（Stop hook）→ 観点別の敵対的レビュー → 判定 を回す、ループ型開発パイプラインです。
回すチェック、変えさせないファイル、成績の測り方、レビュー観点は、差し込む側のリポジトリの `.best-loop/config.json` に書きます。

- 入れ方と差し込み方: リポジトリの [README](../../README.md) の 3 章
- 流れ・止まる条件・設定の書き方: [docs/pipeline.md](docs/pipeline.md)
- 重大度の定義: [docs/review-severity.md](docs/review-severity.md)

| 入っているもの | 名前 |
| :- | :- |
| Stop hook | パイプライン実行中だけ `best-loop gates` を回し、落ちていれば作業に戻す |
| スキル | `/best-loop:loop-run`（対話で回す）、`/best-loop:loop-init`（リポジトリに差し込む） |
| レビュー役 | `best-loop:review-spec` / `review-safety` / `review-realtime` / `review-maintainability` / `review-security` |
| コマンド | `best-loop`（`init` `approve` `run` `gates` `score` `judge` `ctl`） |

動かすには Python 3.10 以上、git、bash が要ります（Python のパッケージは不要）。
