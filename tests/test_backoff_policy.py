'''退避策略：指数退避 + 全抖动的参数与边界。'''

from __future__ import annotations

import pytest

from gateway.backoff import RetryPolicy


def test_defaults_match_requirement():
    '''需求默认值：max_retries=2、基础间隔 500 毫秒、间隔上限 4 秒、Retry-After 上限 10 秒。'''
    policy = RetryPolicy()
    assert policy.max_retries == 2
    assert policy.base_interval == 0.5
    assert policy.max_interval == 4.0
    assert policy.max_retry_after == 10.0
    assert policy.min_remaining_budget == 1.0
    assert policy.max_attempts == 3


@pytest.mark.parametrize(
    'retry_index,expected',
    [
        (0, 0.5),
        (1, 1.0),
        (2, 2.0),
        (3, 4.0),
        (4, 4.0),
    ],
)
def test_backoff_ceiling_is_exponential_capped(retry_index, expected):
    '''退避上限 = min(4 秒, 500 毫秒 * 2 ** n)。'''
    policy = RetryPolicy()
    assert policy.backoff_ceiling(retry_index) == expected


def test_full_jitter_draws_between_zero_and_ceiling():
    '''全抖动：等待 = rand(0, 上限)，落在 [0, 上限] 区间内。'''
    values = [0.0, 0.25, 0.5, 0.75, 0.999]
    for draw in values:
        policy = RetryPolicy(random_source=lambda d=draw: d)
        wait = policy.compute_backoff(2)
        assert wait == pytest.approx(draw * 2.0)
        assert 0.0 <= wait <= policy.backoff_ceiling(2)


def test_full_jitter_never_exceeds_single_interval_cap():
    '''单次间隔上限 4 秒：即使随机源取到接近 1，等待也不超过 4 秒。'''
    policy = RetryPolicy(random_source=lambda: 0.999999)
    for retry_index in range(0, 8):
        wait = policy.compute_backoff(retry_index)
        assert wait <= 4.0


def test_random_source_is_injectable_for_deterministic_assertions():
    '''随机源可注入，便于测试断言等待值。'''
    policy = RetryPolicy(random_source=lambda: 0.5)
    assert policy.compute_backoff(0) == pytest.approx(0.25)
    assert policy.compute_backoff(1) == pytest.approx(0.5)


def test_retry_after_over_ten_seconds_exceeds_limit():
    '''429 的 Retry-After 超过 10 秒时判定为需要转备用厂商。'''
    policy = RetryPolicy()
    assert policy.retry_after_exceeded(10.0) is False
    assert policy.retry_after_exceeded(10.5) is True
    assert policy.retry_after_exceeded(None) is False


def test_invalid_policy_values_are_rejected():
    '''非法参数直接报错，不做静默兜底。'''
    with pytest.raises(ValueError):
        RetryPolicy(max_retries=-1)
    with pytest.raises(ValueError):
        RetryPolicy(base_interval=0)
    with pytest.raises(ValueError):
        RetryPolicy(max_interval=0)
