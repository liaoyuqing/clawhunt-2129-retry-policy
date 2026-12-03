"""会员空间平台 · 模型网关：上游超时与重试策略。

本包实现功能路由级的重试策略（RetryPolicy）与重试执行器（RetryExecutor）：
错误分类、指数退避加全抖动、路由总时限贯穿所有尝试、每次尝试复用同一 request_id
并以递增的 attempt_no 写调用日志。
"""

from .backoff import RetryPolicy
from .call_log import AttemptRecord, CallLog, JsonlCallLogWriter
from .classification import ErrorClassification, classify, parse_retry_after
from .clock import Clock, ManualClock, SystemClock
from .errors import (
    ConnectTimeoutError,
    ContentFilteredError,
    ContextLengthExceededError,
    ProviderFallbackRequired,
    ReadTimeoutError,
    UpstreamError,
    UpstreamErrorKind,
    UpstreamHttpError,
    UpstreamTimeoutError,
)
from .executor import AttemptContext, RetryExecutor
from .routes import RouteConfig, load_routes
from .upstream import translate_exception, translate_status

__all__ = [
    "AttemptContext",
    "AttemptRecord",
    "CallLog",
    "Clock",
    "ConnectTimeoutError",
    "ContentFilteredError",
    "ContextLengthExceededError",
    "ErrorClassification",
    "JsonlCallLogWriter",
    "ManualClock",
    "ProviderFallbackRequired",
    "ReadTimeoutError",
    "RetryExecutor",
    "RetryPolicy",
    "RouteConfig",
    "SystemClock",
    "UpstreamError",
    "UpstreamErrorKind",
    "UpstreamHttpError",
    "UpstreamTimeoutError",
    "classify",
    "load_routes",
    "parse_retry_after",
    "translate_exception",
    "translate_status",
]
