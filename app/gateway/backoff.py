"""重试策略：指数退避 + 全抖动。

需求参数（默认值）：

* max_retries = 2（不含首次尝试，总尝试数 = max_retries + 1）
* base_interval = 500 毫秒
* 指数退避并加全抖动：等待 = rand(0, min(cap, base * 2 ** n))
* 单次间隔上限 cap = 4 秒
* 429 的 Retry-After 最多等 10 秒，超过则转备用厂商
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

#: 随机源：返回 [0, 1) 的浮点数，可注入以便测试断言
RandomSource = Callable[[], float]


def _default_random() -> float:
    import random

    return random.random()


@dataclass(frozen=True)
class RetryPolicy:
    """可重试错误的退避与重试次数策略。"""

    max_retries: int = 2
    base_interval: float = 0.5
    max_interval: float = 4.0
    max_retry_after: float = 10.0
    min_remaining_budget: float = 1.0
    random_source: RandomSource = field(default=_default_random, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.max_retries < 0:
            raise ValueError("max_retries 不能为负")
        if self.base_interval <= 0:
            raise ValueError("base_interval 必须为正")
        if self.max_interval <= 0:
            raise ValueError("max_interval 必须为正")
        if self.max_retry_after <= 0:
            raise ValueError("max_retry_after 必须为正")
        if self.min_remaining_budget < 0:
            raise ValueError("min_remaining_budget 不能为负")

    @property
    def max_attempts(self) -> int:
        """总尝试次数 = 首次尝试 + max_retries 次重试。"""
        return self.max_retries + 1

    def backoff_ceiling(self, retry_index: int) -> float:
        """第 retry_index 次重试（从 0 开始）的退避上限。

        上限 = min(单次间隔上限, 基础间隔 * 2 ** retry_index)，
        再取整到毫秒，避免浮点误差。
        """
        if retry_index < 0:
            raise ValueError("retry_index 不能为负")
        ceiling = min(self.max_interval, self.base_interval * (2 ** retry_index))
        return round(ceiling, 3)

    def compute_backoff(self, retry_index: int) -> float:
        """全抖动退避时长（秒）。

        等待 = rand(0, 上限)，上限 = min(4 秒, 500 毫秒 * 2 ** retry_index)。
        随机源可注入，单元测试据此断言等待值而不真实等待。
        """
        ceiling = self.backoff_ceiling(retry_index)
        draw = float(self.random_source())
        if draw < 0.0:
            draw = 0.0
        elif draw > 1.0:
            draw = 1.0
        return round(draw * ceiling, 3)

    def retry_after_exceeded(self, retry_after: float | None) -> bool:
        """Retry-After 是否超过允许等待的上限（10 秒）。"""
        if retry_after is None:
            return False
        return float(retry_after) > self.max_retry_after

    def wait_for_retry_after(self, retry_after: float) -> float:
        """遵守上游的 Retry-After（秒）。"""
        return round(max(0.0, float(retry_after)), 3)
