# 仕様から完成までのループ型開発パイプライン

Spec Kit で仕様を決め、実装を機械チェックで締め、品質観点ごとの敵対的レビューで仕上げるループです。
**人が見るのは入口（仕様の承認）と出口（PR のマージ）と、例外のときだけ**。ループの途中では人を待たせません。

## 流れ

```text
 人                     エージェント（Claude Code）                      仕組み
 ──                     ─────────────────────────                      ──────
 依頼 ─────▶ 1. 仕様   /speckit-specify → (clarify) → /speckit-plan
                       → /speckit-tasks → (/speckit-analyze)
 ◀────────  spec.md / plan.md / tasks.md
 関門1：承認 python3 loop/approve.py specs/NNN  ─────────────────────▶ approval.json をコミット（= base）
                                                                       既知の失敗テストを記録
            2. 実装    tasks.md のフェーズごとに /speckit-implement
                       止まろうとするたび ─────────────────────────▶ Stop hook → loop/gates.py
                       ◀── [FAIL] があれば差し戻し                       ruff / ruff format / mypy /
                                                                       compileall / unittest /
                                                                       仕様が無改変 / テストを削っていない /
                                                                       フェーズのタスクがすべて [x]
            3. レビュー 観点別のレビュー役（サブエージェント）を並列に
                       spec / safety / realtime / maintainability (+security)
                       → 指摘を JSON で ─────────────────────────▶ loop/review_judge.py が判定
                       ◀── FIX：重大な指摘だけ実装役へ（直す or 反論）
 ◀────────  ESCALATE：人の判断（意見が割れた・直らない・上限）
            4. PR      PASS → PR 本文（経過と持ち越した軽い指摘つき）
 関門2：マージ
```

## 止まる条件

ループを終えるかどうかは LLM ではなく `loop/review_judge.py`（決定的なコード）が決めます。

| 段階 | 次へ進む | 差し戻す | 人に回す |
| :- | :- | :- | :- |
| 実装 | ゲートが全部 OK | Stop hook が [FAIL] を返す（連続8回で Claude Code が打ち切り） | 打ち切られたままゲートが通らない |
| レビュー | 重大（blocker/major）がゼロ | 重大がある → FIX | 反論された指摘の再提出／同じ指摘が3ラウンド／重大の数が減らない／上限ラウンド（既定3）／レビュー結果が読めない |

### レビュー役が終わらなくなる問題への対策

- **重大度の定義**（[review-severity.md](review-severity.md)）：blocker/major には再現する入力か違反した仕様の行（evidence）が必須。ないものは判定役が自動で minor に下げる
- **戻すのは重大だけ**：minor/nit は直させず、PR に「持ち越し」として載せる
- **範囲を差分に限る**：差分の外への指摘は「範囲外（別件）」として記録だけ
- **繰り返しの検出**：同じファイルで似たタイトルの指摘を同じものとみなし、続いたラウンド数を数える
- **反論の仕組み**：実装役は直す代わりに理由つきで反論できる。反論された指摘をレビュー役が再び出したら、意見が割れたとして人へ
- **上限回数**：既定3ラウンド（`LOOP_MAX_ROUNDS`）
- **安全側**：レビュー役の出力が壊れていたら、通さずに人へ

## 人が入る3か所

1. **仕様の承認（入口）**：`loop/approve.py` は人が実行する（`.claude/settings.json` でエージェントには禁止）。承認後に spec.md・plan.md を変えるとゲートが落ちる
2. **PR のマージ（出口）**：ループは PR 本文までを作る。`LOOP_CREATE_PR=1` で draft PR まで作る
3. **例外（ESCALATE）**：`.loop/<feature>/escalation.md` に理由が出る。指摘を受け入れるなら `.loop/<feature>/waivers.json` に書いて（エージェントには禁止）`loop/run.sh specs/NNN --review` で再開

## 使い方

```bash
# 準備（最初の1回）
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
uv tool install specify-cli   # Spec Kit（このリポジトリには導入済み）

# 1. 仕様（Claude Code の対話で）
#    /speckit-specify <作りたいもの>  → /speckit-plan → /speckit-tasks
# 2. 承認（人）
python3 loop/approve.py specs/001-xxx
# 3〜4. ループ（ヘッドレスで一気に）
loop/run.sh specs/001-xxx
#    または対話で:  /goal /loop-run specs/001-xxx の手順に従い、loop/review_judge.py の判定（PASS か ESCALATE）が会話に貼られている
```

## ファイル

| パス | 役割 |
| :- | :- |
| `.claude/skills/speckit-*` | Spec Kit 1.5.1 のスキル（`specify init --here --integration claude` で生成） |
| `.specify/memory/constitution.md` | このリポジトリの原則（安全側、周期処理、テストを弱めない など） |
| `.claude/hooks/stop-gate.sh` | Stop hook。パイプライン中は `loop/gates.py`、それ以外は PR #1 のデモ用チェック |
| `.claude/agents/review-*.md` | 観点別のレビュー役（コードは変えない） |
| `.claude/skills/loop-run/` | 対話で回す手順（/goal と組み合わせる） |
| `loop/approve.py` | 関門1（人が実行） |
| `loop/gates.py` | 機械チェック |
| `loop/review_judge.py` | 判定役（止まる条件） |
| `loop/run.sh` | ヘッドレスのドライバ（`claude -p`、`--agent`、`--json-schema`） |
| `loop/loopctl.py` | 状態、差分の用意、PR 本文などの小物 |
| `.loop/<feature>/` | 実行記録（git には入れない） |

## 限界（今わかっていること）

- 「同じ指摘」の判定はファイルとタイトルの近さだけなので、言い換えに弱い。見逃しても上限ラウンドと「減らない」検出で止まる
- テストの「弱め」の検出は、承認時点のテスト行の削除だけを見る。assert を残したまま意味を変える書き換えは、仕様適合のレビュー役に頼る
- 承認ファイルの改ざん防止は、エージェントへの権限の禁止（`.claude/settings.json`）と git の履歴による。完全な防止ではない
