# Implementation Plan: 指令値の変化率リミッタ

**Branch**: `001-rate-limiter` | **Date**: 2026-12-25 | **Spec**: [spec.md](spec.md)

## Summary

`loopdemo/rate_limit.py` に `RateLimiter` クラスを1つ足す。標準ライブラリだけで書き、`math.isfinite` で異常入力を判定して安全側（前回値保持）に倒す。

## Technical Context

**Language/Version**: Python 3.10+
**Primary Dependencies**: なし（標準ライブラリのみ）
**Testing**: unittest（`tests/test_rate_limit.py`）
**Target Platform**: 制御ループ（1 kHz 想定）から呼ばれるライブラリ
**Performance Goals**: update 1回 O(1)、メモリ確保なし、10 µs 未満
**Constraints**: 例外は作成時と reset の入力異常だけ。update は例外を投げず、異常は `last_fault` で知らせる

## Constitution Check

- I 仕様が先: この計画は spec.md の FR-001〜008 に限る ✓
- II テスト: 受け入れシナリオごとにテストを書く ✓
- III 安全側: FR-004 で前回値保持 ✓
- IV 周期処理: update は算術と比較だけ ✓
- V 小さく: 公開は `RateLimiter`、`update`、`reset`、`value`、`last_fault` だけ ✓

## Project Structure

### Documentation (this feature)

```text
specs/001-rate-limiter/
├── spec.md
├── plan.md
└── tasks.md
```

### Source Code (repository root)

```text
loopdemo/rate_limit.py      # 新規
tests/test_rate_limit.py    # 新規
```

## Complexity Tracking

なし
