"""四场景演示：直接把四条验收标准的场景跑一遍并打印实测值。

与单元测试的区别：这里不依赖 pytest，用真实调用链跑一遍，
把「期望值 / 实测值」以机读格式打印出来，便于人工复核与日志留存。

用法（仓库根目录）：
    python scripts/demo_scenarios.py

退出码 0 表示四个场景全部符合预期。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "app") not in sys.path:
    sys.path.insert(0, str(ROOT / "app"))

from gateway.backoff import RetryPolicy  # noqa: E402
from gateway.call_log import CallLog  # noqa: E402
from gateway.clock import ManualClock  # noqa: E402
from gateway.errors import UpstreamHttpError, UpstreamTimeoutError  # noqa: E402
from gateway.executor import AttemptContext, RetryExecutor  # noqa: E402


class ScriptedUpstream:
    """按脚本依次返回结果或抛异常，并记录每次调用。"""

    def __init__(self, script: list[Any], clock: ManualClock) -> None:
        self.script = list(script)
        self.clock = clock
        self.calls: list[AttemptContext] = []

    @property
    def call_count(self) -> int:
        return len(self.calls)

    async def __call__(self, context: AttemptContext) -> Any:
        self.calls.append(context)
        index = len(self.calls) - 1
        if index >= len(self.script):
            raise AssertionError("上游脚本已用尽，执行器仍发起新尝试")
        outcome = self.script[index]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def http_error(status_code: int, headers: dict[str, str] | None = None) -> UpstreamHttpError:
    return UpstreamHttpError(status_code, headers=headers)


def make_policy() -> RetryPolicy:
    return RetryPolicy(
        max_retries=2,
        base_interval=0.5,
        max_interval=4.0,
        max_retry_after=10.0,
        random_source=lambda: 1.0,
    )


async def scenario_1() -> tuple[str, str, bool]:
    """503、503、200：成功，attempt_no 为 1/2/3。"""
    clock, log = ManualClock(start=1_700_000_000.0), CallLog()
    upstream = ScriptedUpstream([http_error(503), http_error(503), {"answer": "ok"}], clock)
    executor = RetryExecutor(make_policy(), clock=clock, call_log=log)
    result = await executor.execute(upstream, route="chat_completion", timeout_seconds=30.0)
    actual = f"result={result!r} calls={upstream.call_count} attempt_nos={log.attempt_nos()}"
    ok = result == {"answer": "ok"} and upstream.call_count == 3 and log.attempt_nos() == [1, 2, 3]
    expected = "result={'answer': 'ok'} calls=3 attempt_nos=[1, 2, 3]"
    return expected, actual, ok


async def scenario_2() -> tuple[str, str, bool]:
    """400：只调用 1 次。"""
    clock, log = ManualClock(start=1_700_000_000.0), CallLog()
    upstream = ScriptedUpstream([http_error(400)], clock)
    executor = RetryExecutor(make_policy(), clock=clock, call_log=log)
    code = None
    try:
        await executor.execute(upstream, route="chat_completion", timeout_seconds=30.0)
    except Exception as exc:  # noqa: BLE001
        code = getattr(exc, "code", None)
    actual = f"calls={upstream.call_count} attempt_nos={log.attempt_nos()} code={code} sleeps={clock.sleeps}"
    ok = upstream.call_count == 1 and log.attempt_nos() == [1] and clock.sleeps == []
    return "calls=1 attempt_nos=[1] code=UPSTREAM_ERROR sleeps=[]", actual, ok


async def scenario_3() -> tuple[str, str, bool]:
    """429 且 Retry-After=3：等待不少于 3 秒（虚拟时钟）。"""
    clock, log = ManualClock(start=1_700_000_000.0), CallLog()
    upstream = ScriptedUpstream([http_error(429, headers={"Retry-After": "3"}), {"answer": "ok"}], clock)
    executor = RetryExecutor(make_policy(), clock=clock, call_log=log)
    await executor.execute(upstream, route="chat_completion", timeout_seconds=30.0)
    actual = f"calls={upstream.call_count} sleeps={clock.sleeps} attempt_nos={log.attempt_nos()}"
    ok = upstream.call_count == 2 and clock.sleeps == [3.0] and clock.sleeps[0] >= 3.0
    return "calls=2 sleeps=[3.0] attempt_nos=[1, 2]", actual, ok


async def scenario_4() -> tuple[str, str, bool]:
    """剩余不足 1 秒：504 UPSTREAM_TIMEOUT，不再发起调用。"""
    clock, log = ManualClock(start=1_700_000_000.0), CallLog()
    upstream = ScriptedUpstream([http_error(503), http_error(503)], clock)
    executor = RetryExecutor(make_policy(), clock=clock, call_log=log)
    status = None
    code = None
    try:
        await executor.execute(upstream, route="chat_completion", timeout_seconds=0.5)
    except UpstreamTimeoutError as exc:
        status, code = exc.http_status, exc.code
    actual = f"calls={upstream.call_count} status={status} code={code} sleeps={clock.sleeps}"
    ok = upstream.call_count == 1 and status == 504 and code == "UPSTREAM_TIMEOUT" and clock.sleeps == []
    return "calls=1 status=504 code=UPSTREAM_TIMEOUT sleeps=[]", actual, ok


async def main() -> int:
    scenarios = [
        ("AC1 503/503/200 依次返回", scenario_1),
        ("AC2 400 不可重试", scenario_2),
        ("AC3 429 遵守 Retry-After", scenario_3),
        ("AC4 剩余不足 1 秒返回 504", scenario_4),
    ]
    print("# 四场景演示（可注入时钟，无真实等待）")
    print("# 字段：场景 | 期望值 | 实测值 | 结论")
    failures = 0
    for label, fn in scenarios:
        expected, actual, ok = await fn()
        verdict = "PASS" if ok else "FAIL"
        failures += 0 if ok else 1
        print(f"{label} | {expected} | {actual} | {verdict}")
    print(f"ALL | 四个场景全部符合预期 | failures={failures} | " + ("PASS" if failures == 0 else "FAIL"))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))