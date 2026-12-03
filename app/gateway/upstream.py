'''上游 HTTP 调用：把厂商 HTTP 响应翻译成本模块的错误类型。

厂商地址与密钥都来自环境变量（配置里只写变量名），本模块不内置任何地址。
'''

from __future__ import annotations

from typing import Any, Mapping

from .errors import (
    ConnectTimeoutError,
    ContentFilteredError,
    ContextLengthExceededError,
    ReadTimeoutError,
    UpstreamHttpError,
)


def _body_code(body: Any) -> str | None:
    '''从上游 JSON 响应体里取出业务错误码。'''
    if isinstance(body, Mapping):
        for key in ('code', 'error_code', 'error'):
            value = body.get(key)
            if isinstance(value, str) and value:
                return value
            if isinstance(value, Mapping):
                nested = value.get('code')
                if isinstance(nested, str) and nested:
                    return nested
    return None


def translate_status(
    status_code: int,
    body: Any = None,
    headers: Mapping[str, Any] | None = None,
) -> Exception:
    '''把上游非 2xx 响应翻译成本模块的错误类型。'''
    code = _body_code(body)
    upper = code.upper() if code else ''
    if upper in {'CONTENT_FILTERED', 'CONTENT_FILTER', 'SAFETY_FILTERED'}:
        return ContentFilteredError(
            '命中上游内容安全过滤',
            http_status=status_code,
            code=code,
            headers=headers,
        )
    if upper in {
        'CONTEXT_LENGTH_EXCEEDED',
        'CONTEXT_LENGTH_EXCEEDED_ERROR',
        'MAX_TOKENS_EXCEEDED',
        'PROMPT_TOO_LONG',
        'CONTEXT_OVERFLOW',
    }:
        return ContextLengthExceededError(
            '上下文超出上游允许的长度',
            http_status=status_code,
            code=code,
            headers=headers,
        )
    retry_after = None
    if headers:
        for key, value in headers.items():
            if str(key).lower() == 'retry-after':
                retry_after = value
                break
    error = UpstreamHttpError(status_code, headers=headers, body=body)
    if code:
        error.code = code
    if retry_after is not None:
        error.retry_after = retry_after
    return error


def translate_exception(exc: BaseException) -> Exception:
    '''把 HTTP 客户端异常翻译成本模块的错误类型。'''
    name = type(exc).__name__.lower()
    if 'connecttimeout' in name or 'connect_timeout' in name:
        return ConnectTimeoutError('连接上游超时')
    if 'readtimeout' in name or 'read_timeout' in name:
        return ReadTimeoutError('读取上游响应超时')
    return exc
