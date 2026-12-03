'''总时限边界的补充用例：等待本身也不允许把时限耗穿。'''

from __future__ import annotations

import pytest

from conftest import ScriptedUpstream, http_error

from gateway.backoff import RetryPolicy
from gateway.errors import UpstreamTimeoutError
from gateway.executor import RetryExecutor


def _policy(**overrides) -> RetryPolicy:
    params = {
        'max_retries': 2,
        'base_interval': 0.5,
        'max_interval': 4.0,
        'max_retry_after': 10.0,
        'random_source': lambda: 1.0,
    }
    params.update(overrides)
    return RetryPolicy(**params)


@pytest.mark.asyncio
async def test_wait_that_would_exhaust_the_budget_is_skipped(clock, call_log):
    '''等完这一轮就不足 1 秒时，不睡这一觉，直接 504。'''
    upstream = ScriptedUpstream([http_error(503)], clock)
    executor = RetryExecutor(_policy(), clock=clock, call_log=call_log)

    with pytest.raises(UpstreamTimeoutError) as excinfo:
        await executor.execute(upstream, route='chat_completion', timeout_seconds=1.2)

    assert upstream.call_count == 1
    assert excinfo.value.code == 'UPSTREAM_TIMEOUT'
    assert clock.sleeps == []


@pytest.mark.asyncio
async def test_deadline_is_shared_across_attempts_not_reset_per_attempt(clock, call_log):
    '''总时限是同一个截止时刻，不会因为重试而重新计时。'''
    upstream = ScriptedUpstream(
        [http_error(503), http_error(503), {'answer': 'ok'}],
        clock,
        cost_seconds=0.6,
    )
    executor = RetryExecutor(_policy(), clock=clock, call_log=call_log)

    await executor.execute(upstream, route='chat_completion', timeout_seconds=30.0)

    deadlines = {c.deadline_at for c in upstream.calls}
    assert len(deadlines) == 1
    assert deadlines.pop() == pytest.approx(1_700_000_000.0 + 30.0)


@pytest.mark.asyncio
async def test_exactly_one_second_left_still_allows_a_retry(clock, call_log):
    '''剩余恰好 1 秒（不小于 1 秒）时仍允许再试一次。'''
    upstream = ScriptedUpstream([http_error(503), {'answer': 'ok'}], clock)
    executor = RetryExecutor(_policy(random_source=lambda: 0.0), clock=clock, call_log=call_log)

    result = await executor.execute(
        upstream, route='chat_completion', timeout_seconds=1.0
    )

    assert result == {'answer': 'ok'}
    assert upstream.call_count == 2
