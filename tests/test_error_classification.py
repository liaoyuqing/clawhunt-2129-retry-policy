'''错误分类：与 README 的错误分类表逐条对应。'''

from __future__ import annotations

import pytest

from conftest import http_error

from gateway.classification import classify, parse_retry_after
from gateway.errors import (
    ContentFilteredError,
    ContextLengthExceededError,
    ConnectTimeoutError,
    ReadTimeoutError,
    UpstreamError,
    UpstreamErrorKind,
)


@pytest.mark.parametrize('status_code', [500, 502, 503, 504])
def test_server_errors_are_retryable(status_code):
    '''可重试：500 / 502 / 503 / 504。'''
    result = classify(http_error(status_code))
    assert result.retryable is True
    assert result.kind is UpstreamErrorKind.SERVER_ERROR
    assert result.http_status == status_code


@pytest.mark.parametrize('status_code', [400, 401, 403])
def test_client_errors_are_not_retryable(status_code):
    '''不可重试：400 / 401 / 403。'''
    result = classify(http_error(status_code))
    assert result.retryable is False
    assert result.http_status == status_code


def test_429_is_retryable_and_carries_retry_after():
    '''可重试：429，且解析 Retry-After。'''
    result = classify(http_error(429, headers={'Retry-After': '3'}))
    assert result.retryable is True
    assert result.kind is UpstreamErrorKind.RATE_LIMITED
    assert result.retry_after == 3.0


def test_connect_timeout_is_retryable():
    '''可重试：连接超时。'''
    result = classify(ConnectTimeoutError('连接超时'))
    assert result.retryable is True
    assert result.kind is UpstreamErrorKind.CONNECT_TIMEOUT


def test_read_timeout_is_retryable():
    '''可重试：非流式读超时。'''
    result = classify(ReadTimeoutError('读取超时'))
    assert result.retryable is True
    assert result.kind is UpstreamErrorKind.READ_TIMEOUT


def test_content_filtered_is_not_retryable():
    '''不可重试：CONTENT_FILTERED。'''
    result = classify(ContentFilteredError('命中过滤'))
    assert result.retryable is False
    assert result.kind is UpstreamErrorKind.CONTENT_FILTERED


def test_context_length_exceeded_is_not_retryable():
    '''不可重试：上下文超长。'''
    result = classify(ContextLengthExceededError('上下文超长'))
    assert result.retryable is False
    assert result.kind is UpstreamErrorKind.CONTEXT_LENGTH_EXCEEDED


def test_business_code_inside_body_is_not_retryable():
    '''厂商用业务码表达内容过滤与上下文超长时，同样不可重试。'''
    filtered = UpstreamError('命中过滤', http_status=400, code='CONTENT_FILTERED')
    assert classify(filtered).retryable is False
    assert classify(filtered).kind is UpstreamErrorKind.CONTENT_FILTERED

    too_long = UpstreamError('上下文超长', http_status=400, code='CONTEXT_LENGTH_EXCEEDED')
    assert classify(too_long).retryable is False
    assert classify(too_long).kind is UpstreamErrorKind.CONTEXT_LENGTH_EXCEEDED


def test_unknown_error_is_not_retryable():
    '''未识别的错误按不可重试处理，不做盲目重试。'''
    result = classify(ValueError('未知问题'))
    assert result.retryable is False
    assert result.kind is UpstreamErrorKind.UNKNOWN


@pytest.mark.parametrize(
    'raw,expected',
    [
        ('3', 3.0),
        (3, 3.0),
        ('3.5', 3.5),
        ('', None),
        ('not-a-number', None),
        (None, None),
    ],
)
def test_parse_retry_after_accepts_seconds(raw, expected):
    '''Retry-After 解析：秒数形式可解析，无法解析时返回 None。'''
    assert parse_retry_after(raw) == expected


def test_parse_retry_after_accepts_http_date():
    '''Retry-After 也支持 HTTP-date 形式，按参考时刻换算成秒数。'''
    from datetime import datetime, timezone
    from email.utils import format_datetime

    reference = 1_700_000_000.0
    http_date = format_datetime(
        datetime.fromtimestamp(reference + 10, timezone.utc), usegmt=True
    )
    seconds = parse_retry_after(http_date, now=reference)
    assert seconds is not None
    assert seconds == pytest.approx(10.0, abs=0.5)

    # 已经过去的 HTTP-date 不应给出负的等待时长
    past = parse_retry_after(http_date, now=reference + 60)
    assert past == 0.0
