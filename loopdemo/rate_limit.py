"""指令値の変化率リミッタ（specs/001-rate-limiter）。"""

import math


class RateLimiter:
    """出力の変化を 1 秒あたり rate 以下に制限する。"""

    def __init__(self, rate: float, initial: float = 0.0) -> None:
        if not (math.isfinite(rate) and rate > 0):
            raise ValueError(f"rate は正の有限値: {rate!r}")
        self.rate = rate
        self._value = 0.0
        self.last_fault: str | None = None
        # 初期値も reset と同じ検査を通す（有限でなければ作れない方が安全）
        self.reset(initial)

    @property
    def value(self) -> float:
        """現在の出力。"""
        return self._value

    def reset(self, value: float) -> None:
        """出力を value にし、異常の記録を消す。"""
        if not math.isfinite(value):
            raise ValueError(f"value は有限値: {value!r}")
        self._value = value
        self.last_fault = None

    def update(self, target: float, dt: float) -> float:
        """target に向けて最大 rate * dt だけ近づけ、新しい出力を返す。

        target が有限でない、または dt が正の有限値でないときは出力を変えず、
        last_fault に理由を入れる。
        """
        if not math.isfinite(target):
            self.last_fault = f"target が有限でない: {target!r}"
            return self._value
        if not (math.isfinite(dt) and dt > 0):
            self.last_fault = f"dt が正の有限値でない: {dt!r}"
            return self._value
        self.last_fault = None
        step = self.rate * dt
        diff = target - self._value
        if abs(diff) <= step:
            self._value = target
        else:
            self._value += math.copysign(step, diff)
        return self._value
