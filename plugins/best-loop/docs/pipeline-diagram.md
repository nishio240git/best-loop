# パイプラインの図

best-loop のループを、工程・機械チェック・レビュー・止まる条件・人が入る場所ごとに図にしたものです。
GitHub ではそのまま図として表示されます。中身の説明は [pipeline.md](pipeline.md)、重大度は [review-severity.md](review-severity.md) にあります。

色の意味は次のとおりです。

- 黄色：人がやること
- 青：エージェント（Claude）がやること
- 緑：決まったコードが判定すること
- 赤：止まって人に回るところ

## 1. 全体の流れ

```mermaid
flowchart TD
    classDef human fill:#fff4c2,stroke:#b8860b,color:#000
    classDef agent fill:#dbeafe,stroke:#1d4ed8,color:#000
    classDef code fill:#dcfce7,stroke:#15803d,color:#000
    classDef stop fill:#fee2e2,stroke:#b91c1c,color:#000

    REQ["依頼"]:::human --> SPEC["仕様を書く<br/>/speckit-specify → plan → tasks"]:::agent
    SPEC --> APPROVE{{"関門1: 仕様の承認<br/>best-loop approve（人だけ）<br/>既知の失敗・skip・テスト数を記録"}}:::human
    APPROVE --> START["ctl start<br/>承認の起点を固定し、開始時点を記録"]:::code
    START --> DIRTY{"承認時点から変わった<br/>ファイルがある？"}:::code
    DIRTY -- "ない" --> PHASE
    DIRTY -- "ある（既定 stop）" --> STOP0["始めない<br/>コミットして承認し直す／--review／exclude"]:::stop
    DIRTY -- "ある（LOOP_DIRTY_START=exclude）" --> PHASE

    subgraph IMPL["段階2: フェーズごとの実装"]
        PHASE["実装役が1フェーズ実装<br/>claude -p /speckit-implement"]:::agent --> STOPHOOK{"Stop hook<br/>best-loop gates"}:::code
        STOPHOOK -- "FAIL（8回まで差し戻し）" --> PHASE
        STOPHOOK -- "全部 OK" --> NEXTP{"次のフェーズ？"}:::code
        NEXTP -- "ある" --> PHASE
    end
    NEXTP -- "全部終わった" --> FINAL{"最終の機械チェック"}:::code
    STOPHOOK -- "8回で打ち切り、まだ FAIL" --> ESC
    FINAL -- "FAIL" --> ESC
    FINAL -- "OK、LOOP_NO_REVIEW=1" --> PRBODY
    FINAL -- "OK" --> PREP

    subgraph REVIEW["段階3: 観点別の敵対的レビュー（ラウンド N）"]
        PREP["ctl prepare-round<br/>開始時点からの差分だけを渡す"]:::code --> REVIEWERS["レビュー役を並列に<br/>spec / safety / realtime / maintainability<br/>（任意で interrogate）"]:::agent
        REVIEWERS --> JUDGE{"判定役 best-loop judge"}:::code
    end

    JUDGE -- "PASS: 重大ゼロ" --> PRBODY["PR 本文を作る<br/>経過・持ち越し・作り直し・学んだチェック"]:::code
    JUDGE -- "FIX: 重大あり" --> PROMOTE["同じ指摘が2ラウンド続き check があれば<br/>機械チェック learned-* に昇格"]:::code
    PROMOTE --> FIX["実装役が直す<br/>to-fix.md（場所と直し方）<br/>fixed／disputed を返す"]:::agent
    FIX --> AFTER{"直したあとの機械チェック<br/>（学んだチェックを含む）"}:::code
    AFTER -- "OK" --> PREP
    AFTER -- "FAIL、作り直しが残っている" --> REBUILD
    AFTER -- "FAIL、作り直しを使い切った" --> ESC
    JUDGE -- "REBUILD: 修理2回で直らない" --> REBUILD["ctl rebuild<br/>開始時点に戻す（前の試みは attempts/ に保存）<br/>rebuild.md を読ませる"]:::code
    REBUILD --> PHASE
    JUDGE -- "ESCALATE" --> ESC{{"関門3: 人の判断<br/>escalation.md"}}:::stop
    ESC -- "受け入れる（waivers.json）／自分で直す" --> PREP
    ESC -- "仕様が悪い" --> APPROVE
    PRBODY --> MERGE{{"関門2: PR のマージ（人）"}}:::human
```

## 2. 判定役の決め方（毎ラウンド）

上から順に当てはまるかを見て、最初に当たったものに決まります。LLM ではなく `loop/review_judge.py` の決まったコードです。

```mermaid
flowchart TD
    classDef code fill:#dcfce7,stroke:#15803d,color:#000
    classDef stop fill:#fee2e2,stroke:#b91c1c,color:#000
    classDef go fill:#dbeafe,stroke:#1d4ed8,color:#000

    IN["レビュー役の JSON を読む"]:::code --> READ{"全部読めた？"}:::code
    READ -- "読めない" --> E1["ESCALATE<br/>安全側"]:::stop
    READ -- "読めた" --> CLS["分ける<br/>根拠なしの重大 → minor に降格<br/>差分の外 → 範囲外<br/>minor・nit → 持ち越し<br/>人が受け入れた（key かタイトルが同じ） → 除外"]:::code
    CLS --> ZERO{"重大（blocker/major）が残る？"}:::code
    ZERO -- "ゼロ、tasks.md に未完あり" --> E2["ESCALATE<br/>フェーズ飛ばしの疑い"]:::stop
    ZERO -- "ゼロ" --> PASS["PASS"]:::go
    ZERO -- "ある" --> DISP{"反論された指摘が<br/>再提出された？"}:::code
    DISP -- "はい" --> E3["ESCALATE<br/>意見が割れた"]:::stop
    DISP -- "いいえ" --> RB{"同じ指摘が3ラウンド続き<br/>作り直しが残っている？"}:::code
    RB -- "はい" --> REB["REBUILD"]:::go
    RB -- "いいえ" --> STUCK{"同じ指摘が3ラウンド以上？"}:::code
    STUCK -- "はい" --> E4["ESCALATE<br/>詰まった"]:::stop
    STUCK -- "いいえ" --> DEC{"重大の数が3ラウンド減らない？<br/>（作り直し後のラウンドだけで数える）"}:::code
    DEC -- "はい" --> E5["ESCALATE<br/>減らない"]:::stop
    DEC -- "いいえ" --> CAP{"上限ラウンド？<br/>（既定3、作り直しのたびに+2）"}:::code
    CAP -- "はい" --> E6["ESCALATE<br/>上限"]:::stop
    CAP -- "いいえ" --> FIX["FIX"]:::go
```

「同じ指摘」は、レビュー役が付ける `repeats`（前ラウンドの key）か、同じファイルでタイトルが近いかで決めます。

## 3. 機械チェック（ゲート）の中身

`best-loop gates` が上から順に回します。Stop hook、各フェーズの終わり、最終チェック、修理のあとの4か所で同じものが動きます。

```mermaid
flowchart LR
    classDef code fill:#dcfce7,stroke:#15803d,color:#000

    A["承認の起点<br/>開始時点から動いていない"]:::code --> B["spec-intact<br/>仕様一式が承認後に変わっていない<br/>（tasks.md はチェックだけ）"]:::code
    B --> C["frozen<br/>変えてはいけないファイル"]:::code
    C --> D["append-only<br/>テストの行を消していない"]:::code
    D --> E["設定のゲート<br/>build・lint・型・unittest<br/>（新しい失敗・skip・件数の減り）"]:::code
    E --> F["学んだチェック learned-*<br/>（フェーズの途中では回さない）"]:::code
    F --> G["成績 score<br/>しきい値があれば合否"]:::code
    G --> H["phase-done<br/>フェーズのタスクがすべて [x]"]:::code
```

## 4. エージェントにさせないこと（PreToolUse hook）

```mermaid
flowchart LR
    classDef stop fill:#fee2e2,stroke:#b91c1c,color:#000
    classDef code fill:#dcfce7,stroke:#15803d,color:#000

    T["ツールを使う前<br/>hooks/guard.sh → loop/guard.py"]:::code --> X1["いつでも拒否<br/>best-loop approve（どの呼び方でも）"]:::stop
    T --> X2["実行中だけ拒否<br/>frozen への Edit/Write・checkout/restore<br/>checkout . ・reset --hard・stash・clean<br/>approval.json と .loop の記録の書き換え・削除"]:::stop
    T --> X3["入力が読めない・python3 が動かない<br/>→ 安全側で拒否"]:::stop
```
