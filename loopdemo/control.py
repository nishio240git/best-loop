"""ロボット制御でよく使う小さな関数。

このファイルにはわざとバグが入っています。tests/ のテストが落ちる状態から、
/goal と Stop hook のループで Claude に直させるための題材です。
"""
import math


def clamp(x, lo, hi):
    """x を [lo, hi] に収める。"""
    return max(lo, min(hi, x))


def wrap_angle(rad):
    """角度 [rad] を [-pi, pi) に正規化する。"""
    return rad % (2 * math.pi)


def moving_average(xs, n):
    """直近 n 個の移動平均を、先頭から n 個そろった位置ごとに返す。"""
    out = []
    for i in range(len(xs) - n):
        window = xs[i:i + n]
        out.append(sum(window) / n)
    return out


class PID:
    """離散時間の PID 制御器。output_limits を与えると出力を飽和させ、
    飽和中は積分を止める（アンチワインドアップ）。"""

    def __init__(self, kp, ki, kd, output_limits=None):
        self.kp = kp
        self.ki = ki
        self.kd = kd
        self.output_limits = output_limits
        self.integral = 0.0
        self.prev_error = None

    def reset(self):
        self.integral = 0.0
        self.prev_error = None

    def update(self, error, dt):
        """誤差 error と周期 dt [s] から操作量を返す。"""
        self.integral += error
        if self.prev_error is None:
            derivative = 0.0
        else:
            derivative = (error - self.prev_error) / dt
        self.prev_error = error
        return self.kp * error + self.ki * self.integral + self.kd * derivative
