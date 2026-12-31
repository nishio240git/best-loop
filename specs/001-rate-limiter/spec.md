# Feature Specification: 指令値の変化率リミッタ

**Feature Branch**: `001-rate-limiter`

**Created**: 2026-12-25

**Status**: Draft

**Input**: User description: "loopdemo に、モーターへの指令値が急に飛ばないよう、1秒あたりの変化量を制限するレートリミッタを足したい。異常な入力のときは安全側に倒したい。"

## User Scenarios & Testing *(mandatory)*

### User Story 1 - 変化率を制限する (Priority: P1)

制御ループの開発者として、目標値が急に変わっても、指令値が設定した変化率（単位/秒）以上には変わらないようにしたい。
モーターや減速機に急な負荷をかけないためです。

**Why this priority**: これがないと機能として成り立たない。

**Independent Test**: 目標値をステップで変え、毎周期の出力の差が `rate * dt` 以下で、最終的に目標値に一致することを確かめる。

**Acceptance Scenarios**:

1. **Given** rate=2.0、出力が 0.0、**When** 目標 10.0 を dt=0.1 で1回与える、**Then** 出力は 0.2
2. **Given** rate=2.0、出力が 0.0、**When** 目標 10.0 を dt=0.1 で100回与える、**Then** 出力は 10.0 ちょうどで、それを超えない
3. **Given** rate=2.0、出力が 0.0、**When** 目標 -10.0 を dt=0.1 で1回与える、**Then** 出力は -0.2
4. **Given** 出力と目標の差が `rate * dt` 以下、**When** update する、**Then** 出力は目標値そのもの

---

### User Story 2 - 異常な入力で安全側に倒す (Priority: P2)

制御ループの開発者として、センサの断線や上位の不具合で目標値や周期がおかしくなっても、指令値が暴れないようにしたい。

**Why this priority**: 実機で使うには必須だが、P1 がないと意味がない。

**Independent Test**: NaN・inf の目標値、0 や負や NaN の dt を与え、出力が前回値のまま変わらないことと、呼び出し元が異常を知れることを確かめる。

**Acceptance Scenarios**:

1. **Given** 出力が 1.0、**When** 目標 NaN（または ±inf）で update する、**Then** 出力は 1.0 のまま、`last_fault` が理由を示す
2. **Given** 出力が 1.0、**When** dt が 0、負、NaN、inf のいずれかで update する、**Then** 出力は 1.0 のまま、`last_fault` が理由を示す
3. **Given** 異常のあと、**When** 正常な入力で update する、**Then** 通常どおり制限しながら動き、`last_fault` は None に戻る

---

### User Story 3 - 初期値とリセット (Priority: P3)

制御ループの開発者として、起動時や再起動時に、今の実機の値から滑らかに動き始めたい。

**Independent Test**: 初期値を与えて作る／reset する と、そこから制限つきで動くことを確かめる。

**Acceptance Scenarios**:

1. **Given** initial=5.0 で作る、**When** 目標 5.0 で update、**Then** 出力 5.0
2. **Given** 動作中、**When** reset(3.0)、**Then** 出力は 3.0、`last_fault` は None

### Edge Cases

- rate が 0 以下、NaN、inf のときは作成時に `ValueError`（作れない方が安全）
- reset に NaN・inf を渡したら `ValueError` で、状態は変えない
- initial に NaN・inf を渡したら作成時に `ValueError`（作れない方が安全。reset と同じ扱い）
- dt が非常に大きい（通信が途絶えたあと）ときも、1回の変化は `rate * dt` を超えない（このとき目標に一気に到達しうるのは仕様どおり）

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: `RateLimiter(rate, initial=0.0)` を作れる。rate は 1秒あたりの最大変化量（正の有限値）
- **FR-002**: `update(target, dt)` は出力を `rate * dt` を超えない範囲で目標に近づけ、新しい出力を返す
- **FR-003**: 目標との差が `rate * dt` 以下なら、出力は目標値に一致する（行き過ぎない）
- **FR-004**: target が有限でない、または dt が正の有限値でないとき、出力を変えずに前回値を返し、`last_fault` に理由（文字列）を入れる
- **FR-005**: 正常な update のあと `last_fault` は None
- **FR-006**: rate が正の有限値でなければ作成時に `ValueError`
- **FR-007**: `reset(value)` で出力を value にし、`last_fault` を None にする。value が有限でなければ `ValueError`
- **FR-008**: 現在の出力を `value` 属性（読み取り）で取れる
- **FR-009**: initial が有限でなければ作成時に `ValueError`（2026-12-25 追記。レビュー R1-safety-1 で見つかった仕様の穴）

### Key Entities

- **RateLimiter**: 最大変化率、現在の出力、直近の異常の理由を持つ

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 受け入れシナリオすべてがテストで確かめられ、通る
- **SC-002**: 1回の update が O(1) で、1 kHz の制御ループから呼べる（1回 10 µs 未満が目安）

## Assumptions

- 1次元のスカラー値を扱う。多次元は対象外
- 時刻は呼び出し元が dt [s] として渡す
