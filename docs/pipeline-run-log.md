# パイプライン実行記録

## 2026-12-25 題材 `specs/001-rate-limiter`（指令値の変化率リミッタ）

**回し方について**：作成したコンテナでは Claude Code CLI にサインインできなかったため、`loop/run.sh`（`claude -p`）での通しは回していません。
代わりに同じ手順を手で踏みました。実装役は私、レビュー役は `.claude/agents/review-*.md` をそのまま渡したサブエージェント4つ（並列）、
ゲート・判定・PR 本文はリポジトリのスクリプトそのものです。仕様の承認も実演のため私が代行しました（本来は人が行います）。

### 流れ

| 段階 | 結果 |
| :- | :- |
| 仕様 | spec.md（ユーザーストーリー3つ、FR-001〜008）、plan.md、tasks.md（3フェーズ6タスク）を Spec Kit のテンプレートに沿って作成 |
| 承認 | `loop/approve.py` でコミット 726e9ae。既存デモ（PR #1）のわざと落ちるテスト7件を「既知の失敗」として記録 |
| Phase 1 | テストを先に書く → Stop hook が `tests`（新しい失敗）と `phase-done` で差し戻し → 実装 → 通過 |
| Phase 2・3 | 一度で通過 |
| わざと崩す | spec.md に1行足す・既存テストの assert を1行消す → `spec-intact` と `tests-not-weakened` が落ちることを確認して戻した |
| レビュー1 | **FIX**。safety が blocker 1件：`initial` に NaN/inf を渡すと出力が NaN のまま続き、`last_fault` も None（再現コードつき）。ほか minor 8・nit 2 |
| 修正 | `__init__` で `reset(initial)` を呼び、テストを1本追加。`responses.json` に fixed と記録 |
| レビュー2 | **PASS**（重大ゼロ）。minor 6・nit 3 は PR 本文に「持ち越し」として記載 |

ゲートのログ（`.loop/001-rate-limiter/gates.log`）:

```text
20:58:02 phase=Phase 1 BLOCK ... phase-done=FAIL
20:58:12 phase=Phase 1 BLOCK ... tests=FAIL ... phase-done=FAIL
20:58:18 phase=Phase 1 PASS
20:58:28 phase=Phase 2 PASS
20:58:38 phase=Phase 3 PASS
20:58:39 phase=Phase 3 BLOCK spec-intact=FAIL ... tests-not-weakened=FAIL   ← わざと崩した確認
20:58:40 phase=- PASS
```

### ドライバ（`loop/run.sh`）の配線確認

`CLAUDE_BIN` に代役スクリプトを入れて、制御の流れだけを確かめました。

| 代役の振る舞い | 結果 |
| :- | :- |
| レビュー役が指摘ゼロを返す | PASS → PR 本文を作成（終了コード 0） |
| レビュー役が壊れた出力を返す | 4観点とも「読めない」→ ESCALATE（安全側、終了コード 20） |
| 同じ blocker を出し続け、実装役は何もしない | FIX → FIX → 3ラウンド目に「詰まった」で ESCALATE（終了コード 20） |

この確認で判定役のバグを1つ見つけて直しました（PASS で 0 件だったラウンドを「重大の数が減らない」の計算に入れていた）。

### 分かったこと

- **観点で分けた意味があった**：同じ `initial` の穴を、safety は「実機で暴れる」として blocker、spec は「仕様に書いていない」として minor、maintainability は「検証が2か所で食い違う」として minor と見た。重大度の定義（再現する入力が必須）のおかげで、blocker は1件に絞られた
- **仕様の穴が見つかった**：`initial` の扱いが spec.md にない。実装では ValueError にしたが、仕様の追記は人の判断（PR 本文の持ち越しに載る）
- **重複のまとめは弱い**：「rate が公開属性」を spec と maintainability が別の言い回しで出し、タイトルの近さ（0.55）では1件にまとまらなかった。軽い指摘なのでループには影響しないが、重大指摘が言い換えられると「同じ指摘の繰り返し」を見逃しうる。その場合も上限ラウンドと「減らない」検出で止まる
- **2ラウンドで収束**：「戻すのは重大だけ」にしたことで、minor/nit 9件はループを回さなかった

### 追記：仕様の穴を埋めて承認をやり直す（2026-12-25）

ユーザーの判断で、初期値の扱いを spec.md に追記しました（FR-009：initial が有限でなければ作成時に ValueError、Edge Cases にも1行）。

- 承認後に spec.md を変えたので、まず `spec-intact` ゲートが「spec.md が承認後に変更されています」で落ちることを確かめた（仕組みどおり）
- `loop/approve.py` で承認をやり直し、コミット f018ef9 が新しい起点になった。ゲートは全部 OK（テスト 41 件、新しい失敗なし）
- 承認のやり直しは、ユーザーがチャットで「仕様に追記して」と答えたのを受けて私が代行した。本来はユーザーが `python3 loop/approve.py specs/001-rate-limiter` を実行する
- 注意：承認をやり直すと起点が新しいコミットに移るため、このあとレビューを回すと範囲は追記以降の差分だけになる。実装は FR-009 をすでに満たしており（`test_initial_rejects_non_finite`）、今回は再レビュー不要と判断した
