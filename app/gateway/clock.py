"""可注入时钟。

所有与时间相关的逻辑（当前时刻、退避等待、剩余时限判定）都走 Clock 接口：
生产环境用 SystemClock（真实时钟 + asyncio.sleep），
单元测试用 ManualClock（手动推进，测试中不真实等待）。
"""

from __future__ import annotations

import asyncio
import time
from typing import Protocol, runtime_checkable


@runtime_checkable
class Clock(Protocol):
    """时钟接口：now() 返回秒级时间戳，sleep() 以秒为单位等待。"""

    def now(self) -> float:
        ...

    async def sleep(self, seconds: float) -> None:
        ...


class SystemClock:
    """真实时钟：等待走 asyncio.sleep，不阻塞事件循环。"""

    def now(self) -> float:
        return time.time()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class ManualClock:
    """手动时钟：sleep 立刻返回，只把时间往前推。

    单元测试用它断言「等了多久」与「剩余时限够不够」，全程不真实等待。
    """

    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self._now = float(start)
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self._now

    async def sleep(self, seconds: float) -> None:
        seconds = float(seconds)
        self.sleeps.append(seconds)
        self._now += seconds
        # 让出一次事件循环，保证并发语义与真实 asyncio.sleep 一致
        await asyncio.sleep(0)

    def advance(self, seconds: float) -> None:
        """把当前时刻往前推，用于模拟上游调用本身耗掉的时长。"""
        self._now += float(seconds)
