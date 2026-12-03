"""上游错误类型与错误分类枚举。

分类项与 README 的错误分类表逐条对应：
可重试——连接超时、非流式读超时、429（遵守 Retry-After，最多等 10 秒）、500/502/503/504；
不可重试——400、401、403、内容过滤、上下文超长。
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Mapping


class UpstreamErrorKind(str, Enum):
    """错误分类标识。"""

    CONNECT_TIMEOUT = "connect_timeout"
    READ_TIMEOUT = "read_timeout"
    RATE_LIMITED = "rate_limited"
    SERVER_ERROR = "server_error"
    BAD_REQUEST = "bad_request"
    UNAUTHORIZED = "unauthorized"
    FORBIDDEN = "forbidden"
    CONTENT_FILTERED = "content_filtered"
    CONTEXT_LENGTH_EXCEEDED = "context_length_exceeded"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    UNKNOWN = "unknown"


class UpstreamError(Exception):
    """所有上游失败的基类。

    kind / http_status / code 是类级别的默认值，具体子类可以覆盖；
    实例也可以在构造时覆盖，方便直接包装厂商 SDK 抛出的异常。
    """

    kind: UpstreamErrorKind = UpstreamErrorKind.UNKNOWN
    http_status: int | None = None
    code: str = "UPSTREAM_ERROR"
    fallback_required: bool = False

    def __init__(
        self,
        message: str = "",
        *,
        kind: UpstreamErrorKind | None = None,
        http_status: int | None = None,
        code: str | None = None,
        retry_after: float | None = None,
        headers: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        if kind is not None:
            self.kind = kind
        if http_status is not None:
            self.http_status = int(http_status)
        if code is not None:
            self.code = code
        self.retry_after = retry_after
        self.headers = dict(headers or {})


class UpstreamHttpError(UpstreamError):
    """上游返回了非 2xx 状态码。"""

    def __init__(
        self,
        status_code: int,
        message: str = "",
        *,
        body: Any = None,
        headers: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message or f"上游返回 HTTP {status_code}",
            http_status=int(status_code),
            headers=headers,
        )
        self.status_code = int(status_code)
        self.body = body


class ConnectTimeoutError(UpstreamError):
    """连接上游超时（可重试）。"""

    kind = UpstreamErrorKind.CONNECT_TIMEOUT
    code = "UPSTREAM_CONNECT_TIMEOUT"


class ReadTimeoutError(UpstreamError):
    """非流式读取上游响应超时（可重试）。"""

    kind = UpstreamErrorKind.READ_TIMEOUT
    code = "UPSTREAM_READ_TIMEOUT"


class ContentFilteredError(UpstreamError):
    """命中上游内容安全过滤（不可重试）。"""

    kind = UpstreamErrorKind.CONTENT_FILTERED
    code = "CONTENT_FILTERED"


class ContextLengthExceededError(UpstreamError):
    """上下文超长（不可重试）。"""

    kind = UpstreamErrorKind.CONTEXT_LENGTH_EXCEEDED
    code = "CONTEXT_LENGTH_EXCEEDED"


class UpstreamTimeoutError(UpstreamError):
    """路由总时限耗尽：统一对外 504 UPSTREAM_TIMEOUT。"""

    kind = UpstreamErrorKind.DEADLINE_EXCEEDED
    code = "UPSTREAM_TIMEOUT"
    http_status = 504


class ProviderFallbackRequired(UpstreamError):
    """需要转备用厂商（例如 429 的 Retry-After 超过等待上限）。

    本模块只负责判定并抛出该信号，备用厂商切换由编排层承接。
    """

    code = "UPSTREAM_RETRY_AFTER_EXCEEDED"
    fallback_required = True
