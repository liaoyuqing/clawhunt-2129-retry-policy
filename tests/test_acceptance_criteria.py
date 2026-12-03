'''四条验收标准的直接单元测试。

每个测试函数对应平台验收标准的一条，逐条断言，不依赖其它测试的副作用。
'''

from __future__ import annotations

import pytest

from conftest import ScriptedUpstream, http_error

from gateway.backoff import RetryPolicy
from gateway.errors import UpstreamTimeoutError
from gateway.executor import RetryExecutor


def _policy(**overrides) -> RetryPolicy:
    '''默认策略：max_retries=2、基础间隔 500ms、间隔上限 4s、随机源固定。'''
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
async def test_ac1_503_503_200_succeeds_with_attempt_no_1_2_3(clock, call_log):
    '''AC1：上游依次返回 503、503、200 时调用成功，日志中 attempt_no 为 1、2、3。'''
    upstream = ScriptedUpstream(
        [http_error(503), http_error(503), {'answer': 'ok'}],
        clock,
    )
    executor = RetryExecutor(_policy(), clock=clock, call_log=call_log)

    result = await executor.execute(upstream, route='chat_completion', timeout_seconds=30.0)

    assert result == {'answer': 'ok'}
    assert upstream.call_count == 3
    assert call_log.attempt_nos() == [1, 2, 3]
    records = call_log.records()
    assert [r.outcome for r in records] == ['error', 'error', 'success']
    assert [r.status_code for r in records] == [503, 503, None]
    assert all(r.retryable for r in records[:2])
    # 同一次逻辑请求复用同一个 request_id
    assert len({r.request_id for r in records}) == 1
    assert [c.request_id for c in upstream.calls] == [records[0].request_id] * 3


@pytest.mark.asyncio
async def test_ac2_400_is_called_only_once(clock, call_log):
    '''AC2：上游返回 400 时只调用 1 次（400 属不可重试错误）。'''
    upstream = ScriptedUpstream([http_error(400)], clock)
    executor = RetryExecutor(_policy(), clock=clock, call_log=call_log)

    with pytest.raises(Exception) as excinfo:
        await executor.execute(upstream, route='chat_completion', timeout_seconds=30.0)

    assert upstream.call_count == 1
    assert call_log.attempt_nos() == [1]
    assert getattr(excinfo.value, 'http_status', None) == 400
    assert getattr(excinfo.value, 'code', None) == 'UPSTREAM_ERROR'
    assert clock.sleeps == []


@pytest.mark.asyncio
async def test_ac3_429_retry_after_3_waits_at_least_3_seconds(clock, call_log):
    '''AC3：429 携带 Retry-After=3 秒时，下一次尝试的等待时长不少于 3 秒。'''
    upstream = ScriptedUpstream(
        [http_error(429, headers={'Retry-After': '3'}), {'answer': 'ok'}],
        clock,
    )
    executor = RetryExecutor(_policy(), clock=clock, call_log=call_log)

    await executor.execute(upstream, route='chat_completion', timeout_seconds=30.0)

    assert upstream.call_count == 2
    assert clock.sleeps == [3.0]
    assert clock.sleeps[0] >= 3.0
    assert call_log.attempt_nos() == [1, 2]


@pytest.mark.asyncio
async def test_ac4_less_than_one_second_left_returns_504_without_new_call(clock, call_log):
    '''AC4：剩余时限不足 1 秒时不再重试，返回 504 UPSTREAM_TIMEOUT 且不再调用上游。'''
    upstream = ScriptedUpstream([http_error(503), http_error(503)], clock)
    executor = RetryExecutor(_policy(), clock=clock, call_log=call_log)

    with pytest.raises(UpstreamTimeoutError) as excinfo:
        await executor.execute(upstream, route='chat_completion', timeout_seconds=0.5)

    assert upstream.call_count == 1
    assert excinfo.value.http_status == 504
    assert excinfo.value.code == 'UPSTREAM_TIMEOUT'
    assert call_log.attempt_nos() == [1]
    assert clock.sleeps == []
