'''错误分类：把上游失败映射成「可重试 / 不可重试」以及分类标签。

分类表与 README 的「错误分类表」逐条对应，改动请同时改两处。
'''

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .errors import UpstreamError, UpstreamErrorKind


#: 允许重试的 HTTP 状态码（需求原文：500 / 502 / 503 / 504）
RETRYABLE_STATUS_CODES = frozenset({500, 502, 503, 504})

#: 明确不可重试的 HTTP 状态码（需求原文：400 / 401 / 403）
NON_RETRYABLE_STATUS_CODES = frozenset({400, 401, 403})

#: 不可重试的厂商业务错误码（需求原文：CONTENT_FILTERED / 上下文超长）
CONTENT_FILTERED_CODES = frozenset({'CONTENT_FILTERED', 'CONTENT_FILTER', 'SAFETY_FILTERED'})
CONTEXT_LENGTH_CODES = frozenset({
    'CONTEXT_LENGTH_EXCEEDED',
    'CONTEXT_LENGTH_EXCEEDED_ERROR',
    'MAX_TOKENS_EXCEEDED',
    'PROMPT_TOO_LONG',
    'CONTEXT_OVERFLOW',
})


@dataclass(frozen=True)
class ErrorClassification:
    '''一次上游失败的分类结果。'''

    kind: UpstreamErrorKind
    retryable: bool
    reason: str
    http_status: int | None = None
    code: str | None = None
    retry_after: float | None = None


def header_value(headers: Mapping[str, Any] | None, name: str) -> Any:
    '''大小写不敏感地取一个响应头。'''
    if not headers:
        return None
    target = name.lower()
    for key, value in headers.items():
        if str(key).lower() == target:
            return value
    return None


def parse_retry_after(value: Any, now: float | None = None) -> float | None:
    '''解析 Retry-After 头，返回秒数。

    支持两种格式：

    * 整数或小数秒数（例如 3 表示 3 秒）
    * HTTP-date 形式（例如 Wed, 21 Oct 2015 07:28:00 GMT）

    HTTP-date 形式需要参考时刻才能换算成秒数：传入 now（秒级时间戳）即可保持
    与注入时钟一致；不传则退回系统时钟。无法解析时返回 None，由调用方回退到默认退避计算。
    '''
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        seconds = float(value)
        return seconds if seconds >= 0 else None
    text = str(value).strip()
    if not text:
        return None
    try:
        seconds = float(text)
    except ValueError:
        pass
    else:
        return seconds if seconds >= 0 else None
    try:
        from email.utils import parsedate_to_datetime

        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if parsed is None:
        return None
    try:
        from datetime import datetime, timezone

        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        reference = (
            datetime.now(timezone.utc)
            if now is None
            else datetime.fromtimestamp(now, timezone.utc)
        )
        delta = (parsed - reference).total_seconds()
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return max(0.0, delta)


def classify(error: BaseException, now: float | None = None) -> ErrorClassification:
    '''把一个上游异常分类成可重试 / 不可重试。

    判定顺序：

    1. 已是 UpstreamError：按它自带的 kind / http_status / code 判定；
    2. 否则按 HTTP 状态码判定（500/502/503/504 可重试，400/401/403 不可重试）；
    3. 再看厂商业务错误码（CONTENT_FILTERED / 上下文超长不可重试）；
    4. 最后看异常类型名（连接超时 / 读超时可重试）。

    :param now: 参考时刻（秒级时间戳），用于把 HTTP-date 形式的 Retry-After 换算成秒数。
    '''
    if isinstance(error, UpstreamError):
        return _classify_upstream_error(error, now)
    return _classify_generic(error, now)


def _resolve_retry_after(
    error: UpstreamError, now: float | None
) -> float | None:
    '''Retry-After 优先取异常上已解析的值，否则从响应头解析。'''
    if error.retry_after is not None:
        return parse_retry_after(error.retry_after, now)
    raw = header_value(error.headers, 'Retry-After')
    if raw is None:
        return None
    return parse_retry_after(raw, now)


def _classify_upstream_error(
    error: UpstreamError, now: float | None
) -> ErrorClassification:
    kind = error.kind
    status = error.http_status
    code = error.code
    retry_after = _resolve_retry_after(error, now)

    if kind in (UpstreamErrorKind.CONNECT_TIMEOUT, UpstreamErrorKind.READ_TIMEOUT):
        return ErrorClassification(
            kind=kind,
            retryable=True,
            reason=f'{kind.value} 属于可重试错误',
            http_status=status,
            code=code,
            retry_after=retry_after,
        )
    if kind is UpstreamErrorKind.RATE_LIMITED:
        return ErrorClassification(
            kind=kind,
            retryable=True,
            reason='HTTP 429 属于可重试错误（遵守 Retry-After）',
            http_status=status or 429,
            code=code,
            retry_after=retry_after,
        )
    if kind in (
        UpstreamErrorKind.CONTENT_FILTERED,
        UpstreamErrorKind.CONTEXT_LENGTH_EXCEEDED,
    ):
        return ErrorClassification(
            kind=kind,
            retryable=False,
            reason=f'{kind.value} 属于不可重试错误',
            http_status=status,
            code=code,
        )
    if kind in (
        UpstreamErrorKind.BAD_REQUEST,
        UpstreamErrorKind.UNAUTHORIZED,
        UpstreamErrorKind.FORBIDDEN,
    ):
        return ErrorClassification(
            kind=kind,
            retryable=False,
            reason=f'HTTP {status} 属于不可重试错误',
            http_status=status,
            code=code,
        )
    if kind is UpstreamErrorKind.SERVER_ERROR:
        return ErrorClassification(
            kind=kind,
            retryable=True,
            reason=f'HTTP {status} 属于可重试错误',
            http_status=status,
            code=code,
            retry_after=retry_after,
        )
    if kind is UpstreamErrorKind.DEADLINE_EXCEEDED:
        return ErrorClassification(
            kind=kind,
            retryable=False,
            reason='路由总时限已耗尽，不再重试',
            http_status=status or 504,
            code=code,
        )
    classification = _classify_by_status_and_code(
        status, code, retry_after, error.headers
    )
    if classification is not None:
        return classification
    return ErrorClassification(
        kind=UpstreamErrorKind.UNKNOWN,
        retryable=False,
        reason='未识别的上游错误，按不可重试处理',
        http_status=status,
        code=code,
    )


def _classify_generic(error: BaseException, now: float | None) -> ErrorClassification:
    status = getattr(error, 'status_code', None) or getattr(error, 'status', None)
    if not isinstance(status, int):
        status = None
    code = getattr(error, 'code', None)
    if not isinstance(code, str):
        code = None
    headers = getattr(error, 'headers', None)
    if not isinstance(headers, Mapping):
        headers = None
    retry_after = parse_retry_after(header_value(headers, 'Retry-After'), now)

    classification = _classify_by_status_and_code(
        status, code, retry_after, headers
    )
    if classification is not None:
        return classification

    name = type(error).__name__.lower()
    if 'connecttimeout' in name or 'connect_timeout' in name or 'connectiontimeout' in name:
        return ErrorClassification(
            kind=UpstreamErrorKind.CONNECT_TIMEOUT,
            retryable=True,
            reason='连接上游超时，属于可重试错误',
            http_status=status,
            code=code,
        )
    if 'readtimeout' in name or 'read_timeout' in name:
        return ErrorClassification(
            kind=UpstreamErrorKind.READ_TIMEOUT,
            retryable=True,
            reason='非流式读取上游响应超时，属于可重试错误',
            http_status=status,
            code=code,
        )
    return ErrorClassification(
        kind=UpstreamErrorKind.UNKNOWN,
        retryable=False,
        reason=f'未识别的上游错误（{type(error).__name__}），按不可重试处理',
        http_status=status,
        code=code,
    )


def _classify_by_status_and_code(
    status: int | None,
    code: str | None,
    retry_after: float | None,
    headers: Mapping[str, Any] | None,
) -> ErrorClassification | None:
    if code:
        upper = code.upper()
        if upper in CONTENT_FILTERED_CODES:
            return ErrorClassification(
                kind=UpstreamErrorKind.CONTENT_FILTERED,
                retryable=False,
                reason='命中内容安全过滤，属于不可重试错误',
                http_status=status,
                code=code,
            )
        if upper in CONTEXT_LENGTH_CODES:
            return ErrorClassification(
                kind=UpstreamErrorKind.CONTEXT_LENGTH_EXCEEDED,
                retryable=False,
                reason='上下文超长，属于不可重试错误',
                http_status=status,
                code=code,
            )
    if status == 429:
        return ErrorClassification(
            kind=UpstreamErrorKind.RATE_LIMITED,
            retryable=True,
            reason='HTTP 429 属于可重试错误（遵守 Retry-After）',
            http_status=429,
            code=code,
            retry_after=retry_after,
        )
    if status in RETRYABLE_STATUS_CODES:
        return ErrorClassification(
            kind=UpstreamErrorKind.SERVER_ERROR,
            retryable=True,
            reason=f'HTTP {status} 属于可重试错误',
            http_status=status,
            code=code,
            retry_after=retry_after,
        )
    if status in NON_RETRYABLE_STATUS_CODES:
        kind = {
            400: UpstreamErrorKind.BAD_REQUEST,
            401: UpstreamErrorKind.UNAUTHORIZED,
            403: UpstreamErrorKind.FORBIDDEN,
        }[status]
        return ErrorClassification(
            kind=kind,
            retryable=False,
            reason=f'HTTP {status} 属于不可重试错误',
            http_status=status,
            code=code,
        )
    return None
