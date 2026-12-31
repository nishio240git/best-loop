import math
import unittest

from loopdemo.control import PID, clamp, moving_average, wrap_angle


class TestClamp(unittest.TestCase):
    def test_inside_and_outside(self):
        self.assertEqual(clamp(0.5, 0.0, 1.0), 0.5)
        self.assertEqual(clamp(-2.0, -1.0, 1.0), -1.0)
        self.assertEqual(clamp(3.0, -1.0, 1.0), 1.0)


class TestWrapAngle(unittest.TestCase):
    def test_range(self):
        for deg in range(-720, 721, 15):
            r = wrap_angle(math.radians(deg))
            self.assertGreaterEqual(r, -math.pi)
            self.assertLess(r, math.pi)

    def test_values(self):
        self.assertAlmostEqual(wrap_angle(math.radians(270)), math.radians(-90))
        self.assertAlmostEqual(wrap_angle(math.radians(-190)), math.radians(170))
        self.assertAlmostEqual(wrap_angle(math.pi), -math.pi)


class TestMovingAverage(unittest.TestCase):
    def test_window(self):
        self.assertEqual(moving_average([1, 2, 3, 4], 2), [1.5, 2.5, 3.5])

    def test_window_equals_length(self):
        self.assertEqual(moving_average([2, 4, 6], 3), [4.0])


class TestPID(unittest.TestCase):
    def test_proportional_only(self):
        pid = PID(kp=2.0, ki=0.0, kd=0.0)
        self.assertAlmostEqual(pid.update(1.5, 0.01), 3.0)

    def test_integral_scales_with_dt(self):
        pid = PID(kp=0.0, ki=1.0, kd=0.0)
        for _ in range(100):
            out = pid.update(1.0, 0.01)
        # 1.0 の誤差を 0.01 s × 100 回 = 1 s 積分したら 1.0
        self.assertAlmostEqual(out, 1.0)

    def test_derivative(self):
        pid = PID(kp=0.0, ki=0.0, kd=1.0)
        pid.update(0.0, 0.1)
        self.assertAlmostEqual(pid.update(1.0, 0.1), 10.0)

    def test_output_saturates(self):
        pid = PID(kp=10.0, ki=0.0, kd=0.0, output_limits=(-1.0, 1.0))
        self.assertEqual(pid.update(5.0, 0.01), 1.0)
        self.assertEqual(pid.update(-5.0, 0.01), -1.0)

    def test_anti_windup(self):
        pid = PID(kp=1.0, ki=1.0, kd=0.0, output_limits=(-1.0, 1.0))
        for _ in range(1000):
            pid.update(10.0, 0.01)  # 長く飽和させる
        # 誤差が反転したら、溜まった積分に引きずられずすぐ負側に出る
        self.assertLess(pid.update(-2.0, 0.01), 0.0)

    def test_reset(self):
        pid = PID(kp=0.0, ki=1.0, kd=0.0)
        pid.update(1.0, 1.0)
        pid.reset()
        self.assertAlmostEqual(pid.update(1.0, 1.0), 1.0)


if __name__ == "__main__":
    unittest.main()
