'''测试夹具：可注入时钟、上游 mock、错误构造。

所有测试都用 ManualClock：退避等待只推进虚拟时间，不真实 sleep。
'''

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'app') not in sys.path:
    sys.path.insert(0, str(ROOT / 'app'))

from gateway.call_log import CallLog  # noqa: E402
from gateway.clock import ManualClock  # noqa: E402
from gateway.errors import UpstreamHttpError  # noqa: E402
from gateway.executor import AttemptContext  # noqa: E402


@pytest.fixture()
def clock() -> ManualClock:
    return ManualClock(start=1_700_000_000.0)


@pytest.fixture()
def call_log() -> CallLog:
    return CallLog()


class ScriptedUpstream:
    '''按脚本依次返回结果或抛出异常，并记录每次调用的上下文。

    script 里放返回值表示成功；放异常实例表示抛出该异常。
    cost_seconds 模拟上游调用本身耗掉的时长（推进虚拟时钟）。
    '''

    def __init__(
        self,
        script: list[Any],
        clock: ManualClock,
        *,
        cost_seconds: float = 0.0,
    ) -> None:
        self.script = list(script)
        self.clock = clock
        self.cost_seconds = cost_seconds
        self.calls: list[AttemptContext] = []

    @property
    def call_count(self) -> int:
        return len(self.calls)

    async def __call__(self, context: AttemptContext) -> Any:
        self.calls.append(context)
        if self.cost_seconds:
            self.clock.advance(self.cost_seconds)
        index = len(self.calls) - 1
        if index >= len(self.script):
            raise AssertionError('上游 mock 的脚本已用尽，但执行器又发起了新的一次尝试')
        outcome = self.script[index]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def http_error(
    status_code: int,
    headers: dict[str, str] | None = None,
    body: Any = None,
) -> UpstreamHttpError:
    '''构造一个上游 HTTP 错误。'''
    return UpstreamHttpError(status_code, headers=headers, body=body)
