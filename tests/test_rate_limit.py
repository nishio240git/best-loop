import math
import unittest

from loopdemo.rate_limit import RateLimiter


class TestRateLimit(unittest.TestCase):
    """US1: 変化率を制限する"""

    def test_one_step_is_limited(self):  # US1-1
        rl = RateLimiter(rate=2.0)
        self.assertAlmostEqual(rl.update(10.0, 0.1), 0.2)

    def test_reaches_target_without_overshoot(self):  # US1-2
        rl = RateLimiter(rate=2.0)
        outs = [rl.update(10.0, 0.1) for _ in range(100)]
        self.assertEqual(outs[-1], 10.0)
        self.assertLessEqual(max(outs), 10.0)
        for a, b in zip([0.0, *outs], outs, strict=False):
            self.assertLessEqual(abs(b - a), 2.0 * 0.1 + 1e-12)

    def test_negative_direction(self):  # US1-3
        rl = RateLimiter(rate=2.0)
        self.assertAlmostEqual(rl.update(-10.0, 0.1), -0.2)

    def test_small_difference_snaps_to_target(self):  # US1-4
        rl = RateLimiter(rate=2.0)
        self.assertEqual(rl.update(0.15, 0.1), 0.15)
        self.assertEqual(rl.value, 0.15)

    def test_invalid_rate_is_rejected(self):  # FR-006
        for bad in (0.0, -1.0, math.nan, math.inf):
            with self.subTest(rate=bad), self.assertRaises(ValueError):
                RateLimiter(rate=bad)


class TestRateLimitFaults(unittest.TestCase):
    """US2: 異常な入力で安全側に倒す"""

    def _at_one(self):
        rl = RateLimiter(rate=100.0)
        rl.update(1.0, 1.0)
        self.assertEqual(rl.value, 1.0)
        return rl

    def test_non_finite_target_holds_output(self):  # US2-1
        for bad in (math.nan, math.inf, -math.inf):
            with self.subTest(target=bad):
                rl = self._at_one()
                self.assertEqual(rl.update(bad, 0.01), 1.0)
                self.assertIsNotNone(rl.last_fault)

    def test_bad_dt_holds_output(self):  # US2-2
        for bad in (0.0, -0.01, math.nan, math.inf):
            with self.subTest(dt=bad):
                rl = self._at_one()
                self.assertEqual(rl.update(5.0, bad), 1.0)
                self.assertIsNotNone(rl.last_fault)

    def test_recovers_after_fault(self):  # US2-3
        rl = self._at_one()
        rl.update(math.nan, 0.01)
        self.assertAlmostEqual(rl.update(5.0, 0.01), 2.0)
        self.assertIsNone(rl.last_fault)


class TestRateLimitReset(unittest.TestCase):
    """US3: 初期値とリセット"""

    def test_initial_value(self):  # US3-1
        rl = RateLimiter(rate=1.0, initial=5.0)
        self.assertEqual(rl.update(5.0, 0.01), 5.0)

    def test_initial_rejects_non_finite(self):  # FR-009（レビュー R1-safety-1）
        for bad in (math.nan, math.inf, -math.inf):
            with self.subTest(initial=bad), self.assertRaises(ValueError):
                RateLimiter(rate=1.0, initial=bad)

    def test_reset(self):  # US3-2
        rl = RateLimiter(rate=1.0)
        rl.update(math.nan, 0.01)
        rl.reset(3.0)
        self.assertEqual(rl.value, 3.0)
        self.assertIsNone(rl.last_fault)

    def test_reset_rejects_non_finite(self):  # Edge Case
        rl = RateLimiter(rate=1.0, initial=2.0)
        for bad in (math.nan, math.inf):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                rl.reset(bad)
        self.assertEqual(rl.value, 2.0)


if __name__ == "__main__":
    unittest.main()
