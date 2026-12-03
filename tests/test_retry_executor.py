'''执行器行为：总时限贯穿所有尝试、退避等待、429 转备用厂商、调用日志。'''

from __future__ import annotations

import pytest

from conftest import ScriptedUpstream, http_error

from gateway.backoff import RetryPolicy
from gateway.errors import (
    ProviderFallbackRequired,
    ReadTimeoutError,
    UpstreamTimeoutError,
)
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
async def test_timeout_budget_covers_all_attempts(clock, call_log):
    '''路由的总时限贯穿所有尝试：每次尝试看到的剩余时间在递减。'''
    upstream = ScriptedUpstream(
        [http_error(503), http_error(503), {'answer': 'ok'}],
        clock,
        cost_seconds=0.2,
    )
    executor = RetryExecutor(_policy(), clock=clock, call_log=call_log)

    await executor.execute(upstream, route='chat_completion', timeout_seconds=30.0)

    assert upstream.call_count == 3
    remaining = [c.remaining_seconds for c in upstream.calls]
    assert remaining[0] > remaining[1] > remaining[2]
    # 总时限是同一个截止时刻，不是每次尝试重新给一份
    assert len({c.deadline_at for c in upstream.calls}) == 1


@pytest.mark.asyncio
async def test_backoff_uses_injected_clock_and_does_not_block(clock, call_log):
    '''退避等待走注入时钟的 sleep，测试不真实等待。'''
    upstream = ScriptedUpstream([http_error(503), {'answer': 'ok'}], clock)
    executor = RetryExecutor(_policy(random_source=lambda: 0.5), clock=clock, call_log=call_log)

    await executor.execute(upstream, route='chat_completion', timeout_seconds=30.0)

    assert clock.sleeps == [0.25]
    assert upstream.call_count == 2


@pytest.mark.asyncio
async def test_backoff_grows_exponentially_between_retries(clock, call_log):
    '''指数退避：第 n 次重试的上限是 500ms * 2 ** n，并加全抖动。'''
    upstream = ScriptedUpstream(
        [http_error(503), http_error(503), http_error(503), {'answer': 'ok'}],
        clock,
    )
    executor = RetryExecutor(
        _policy(max_retries=3, random_source=lambda: 1.0),
        clock=clock,
        call_log=call_log,
    )

    await executor.execute(upstream, route='chat_completion', timeout_seconds=60.0)

    assert upstream.call_count == 4
    assert clock.sleeps == [0.5, 1.0, 2.0]


@pytest.mark.asyncio
async def test_retry_budget_exhausted_raises_last_upstream_error(clock, call_log):
    '''重试次数用尽后，把最后一次的上游错误原样抛出。'''
    upstream = ScriptedUpstream([http_error(503), http_error(503), http_error(503)], clock)
    executor = RetryExecutor(_policy(), clock=clock, call_log=call_log)

    with pytest.raises(Exception) as excinfo:
        await executor.execute(upstream, route='chat_completion', timeout_seconds=60.0)

    assert upstream.call_count == 3
    assert getattr(excinfo.value, 'http_status', None) == 503
    assert call_log.attempt_nos() == [1, 2, 3]


@pytest.mark.asyncio
async def test_retry_after_over_ten_seconds_switches_to_backup_provider(clock, call_log):
    '''429 的 Retry-After 超过 10 秒时直接转备用厂商，不再原地重试。'''
    upstream = ScriptedUpstream(
        [http_error(429, headers={'Retry-After': '30'})],
        clock,
    )
    executor = RetryExecutor(_policy(), clock=clock, call_log=call_log)

    with pytest.raises(ProviderFallbackRequired) as excinfo:
        await executor.execute(upstream, route='chat_completion', timeout_seconds=300.0)

    assert upstream.call_count == 1
    assert excinfo.value.fallback_required is True
    assert clock.sleeps == []


@pytest.mark.asyncio
async def test_retry_after_exactly_ten_seconds_is_still_retried(clock, call_log):
    '''Retry-After 恰好 10 秒不算超限，仍按 10 秒等待后重试。'''
    upstream = ScriptedUpstream(
        [http_error(429, headers={'Retry-After': '10'}), {'answer': 'ok'}],
        clock,
    )
    executor = RetryExecutor(_policy(), clock=clock, call_log=call_log)

    await executor.execute(upstream, route='chat_completion', timeout_seconds=300.0)

    assert upstream.call_count == 2
    assert clock.sleeps == [10.0]


@pytest.mark.asyncio
async def test_remaining_budget_below_one_second_stops_before_new_attempt(clock, call_log):
    '''剩余不足 1 秒时不再发起重试，直接 504。'''
    upstream = ScriptedUpstream([http_error(503)], clock, cost_seconds=0.4)
    executor = RetryExecutor(_policy(), clock=clock, call_log=call_log)

    with pytest.raises(UpstreamTimeoutError) as excinfo:
        await executor.execute(upstream, route='chat_completion', timeout_seconds=1.2)

    assert upstream.call_count == 1
    assert excinfo.value.code == 'UPSTREAM_TIMEOUT'


@pytest.mark.asyncio
async def test_non_retryable_error_stops_immediately(clock, call_log):
    '''不可重试错误一次都不重试。'''
    upstream = ScriptedUpstream([ReadTimeoutError('x')], clock)
    executor = RetryExecutor(_policy(), clock=clock, call_log=call_log)

    upstream.script = [http_error(403)]
    with pytest.raises(Exception) as excinfo:
        await executor.execute(upstream, route='chat_completion', timeout_seconds=30.0)

    assert upstream.call_count == 1
    assert getattr(excinfo.value, 'http_status', None) == 403


@pytest.mark.asyncio
async def test_call_log_records_request_id_and_attempt_no(clock, call_log):
    '''调用日志：同一 request_id 下 attempt_no 从 1 递增。'''
    upstream = ScriptedUpstream([http_error(503), {'answer': 'ok'}], clock)
    executor = RetryExecutor(_policy(), clock=clock, call_log=call_log)

    await executor.execute(
        upstream, route='chat_completion', timeout_seconds=30.0, request_id='req-fixed-1'
    )

    records = call_log.for_request('req-fixed-1')
    assert [r.attempt_no for r in records] == [1, 2]
    assert records[0].route == 'chat_completion'
    assert records[0].outcome == 'error'
    assert records[1].outcome == 'success'
    assert records[0].wait_before == 0.0
    assert records[1].wait_before == 0.5
