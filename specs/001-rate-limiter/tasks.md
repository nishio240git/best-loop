# Tasks: 指令値の変化率リミッタ

**Input**: `specs/001-rate-limiter/` の spec.md、plan.md

## Format: `[ID] [P?] [Story] Description`

## Phase 1: User Story 1 - 変化率を制限する (Priority: P1) 🎯 MVP

**Goal**: 目標値へ変化率つきで近づく。 **Independent Test**: 受け入れシナリオ US1-1〜4

### Tests for User Story 1

- [x] T001 [US1] US1 の受け入れシナリオ1〜4と FR-006 のテストを tests/test_rate_limit.py に書く

### Implementation for User Story 1

- [x] T002 [US1] loopdemo/rate_limit.py に RateLimiter（FR-001〜003、FR-006、FR-008）を実装する

**Checkpoint**: US1 のテストがすべて通る

## Phase 2: User Story 2 - 異常な入力で安全側に倒す (Priority: P2)

### Tests for User Story 2

- [x] T003 [US2] US2 の受け入れシナリオ1〜3のテストを tests/test_rate_limit.py に足す

### Implementation for User Story 2

- [x] T004 [US2] update に FR-004・FR-005 の異常入力の扱いと last_fault を実装する

**Checkpoint**: US1・US2 のテストがすべて通る

## Phase 3: User Story 3 - 初期値とリセット (Priority: P3)

- [x] T005 [US3] US3 の受け入れシナリオと reset の Edge Case のテストを足す
- [x] T006 [US3] reset（FR-007）を実装する

**Checkpoint**: すべてのテストが通る
