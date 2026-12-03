'''重试执行器：把 RetryPolicy 应用到一次上游调用上。

关键语义（与需求原文逐条对应）：

* 路由的 timeout_ms 是**总时限**，在第一次尝试前算一次，贯穿所有尝试；
* 剩余时间不足 1 秒时不再发起重试，直接返回 504 UPSTREAM_TIMEOUT；
* 每次尝试复用同一个 request_id，attempt_no 从 1 递增写调用日志；
* 退避等待走 Clock.sleep（生产即 asyncio.sleep），不阻塞事件循环；
* 429 遵守 Retry-After，最多等 10 秒，超过则转备用厂商（抛 ProviderFallbackRequired）。
'''

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from .backoff import RetryPolicy
from .call_log import AttemptRecord, CallLog
from .classification import ErrorClassification, classify
from .clock import Clock, SystemClock
from .errors import (
    ProviderFallbackRequired,
    UpstreamErrorKind,
    UpstreamTimeoutError,
)


@dataclass(frozen=True)
class AttemptContext:
    '''传给上游调用方的上下文。'''

    request_id: str
    attempt_no: int
    deadline_at: float
    remaining_seconds: float

    @property
    def remaining_ms(self) -> int:
        return int(self.remaining_seconds * 1000)


#: 上游调用方：接收 AttemptContext，返回结果或抛异常
UpstreamOperation = Callable[[AttemptContext], Awaitable[Any]]


@dataclass(frozen=True)
class _Decision:
    '''失败后的处理决定。'''

    kind: str
    wait: float = 0.0
    detail: str = ''


class RetryExecutor:
    '''按策略执行一次可重试的上游调用。'''

    def __init__(
        self,
        policy: RetryPolicy | None = None,
        *,
        clock: Clock | None = None,
        call_log: CallLog | None = None,
    ) -> None:
        self.policy = policy or RetryPolicy()
        self.clock = clock or SystemClock()
        self.call_log = call_log if call_log is not None else CallLog()

    def new_request_id(self) -> str:
        '''生成请求级标识；同一次逻辑调用的所有尝试复用它。'''
        return 'req-' + uuid.uuid4().hex[:16]

    async def execute(
        self,
        operation: UpstreamOperation,
        *,
        route: str,
        timeout_seconds: float,
        request_id: str | None = None,
    ) -> Any:
        '''执行上游调用，按策略重试。

        :param operation: 上游调用方，接收 AttemptContext。
        :param route: 功能路由名，写进调用日志。
        :param timeout_seconds: 路由的总时限（秒），贯穿所有尝试。
        :param request_id: 请求标识；不传则自动生成。
        :raises UpstreamTimeoutError: 剩余时限不足 1 秒，对应 504 UPSTREAM_TIMEOUT。
        :raises ProviderFallbackRequired: 429 的 Retry-After 超过等待上限，应转备用厂商。
        '''
        policy = self.policy
        clock = self.clock
        request_id = request_id or self.new_request_id()
        deadline = clock.now() + float(timeout_seconds)
        attempt_no = 0
        wait_before = 0.0

        while True:
            attempt_no += 1
            remaining = deadline - clock.now()
            context = AttemptContext(
                request_id=request_id,
                attempt_no=attempt_no,
                deadline_at=deadline,
                remaining_seconds=max(0.0, remaining),
            )
            started_at = clock.now()
            try:
                result = await operation(context)
            except Exception as exc:
                classification = classify(exc, now=clock.now())
                self.call_log.append(
                    AttemptRecord(
                        request_id=request_id,
                        attempt_no=attempt_no,
                        route=route,
                        outcome='error',
                        started_at=started_at,
                        elapsed=round(clock.now() - started_at, 6),
                        status_code=classification.http_status,
                        error_kind=classification.kind.value,
                        error_code=classification.code,
                        retryable=classification.retryable,
                        reason=classification.reason,
                        wait_before=wait_before,
                        remaining_budget=round(max(0.0, deadline - clock.now()), 6),
                    )
                )
                decision = self._decide(
                    classification=classification,
                    attempt_no=attempt_no,
                    remaining=deadline - clock.now(),
                )
                if decision.kind == 'raise':
                    raise
                if decision.kind == 'fallback':
                    raise ProviderFallbackRequired(
                        decision.detail or '上游要求等待过久，转备用厂商',
                        kind=UpstreamErrorKind.RATE_LIMITED,
                        http_status=429,
                        retry_after=classification.retry_after,
                    ) from exc
                if decision.kind == 'timeout':
                    raise UpstreamTimeoutError(
                        decision.detail or '路由总时限不足，停止重试',
                    ) from exc
                wait_before = decision.wait
                await clock.sleep(wait_before)
                remaining_after_wait = deadline - clock.now()
                if remaining_after_wait < policy.min_remaining_budget:
                    raise UpstreamTimeoutError(
                        '退避等待后剩余时间不足 1 秒，停止重试',
                    )
                continue
            else:
                self.call_log.append(
                    AttemptRecord(
                        request_id=request_id,
                        attempt_no=attempt_no,
                        route=route,
                        outcome='success',
                        started_at=started_at,
                        elapsed=round(clock.now() - started_at, 6),
                        wait_before=wait_before,
                        remaining_budget=round(max(0.0, deadline - clock.now()), 6),
                    )
                )
                return result

    def _decide(
        self,
        *,
        classification: ErrorClassification,
        attempt_no: int,
        remaining: float,
    ) -> _Decision:
        '''决定失败后怎么办：放弃重试 / 转备用厂商 / 504 / 退避后重试。'''
        policy = self.policy

        if not classification.retryable:
            return _Decision('raise', detail=classification.reason)

        # 429 的 Retry-After 超过等待上限：直接转备用厂商
        if classification.kind is UpstreamErrorKind.RATE_LIMITED:
            retry_after = classification.retry_after
            if retry_after is not None and policy.retry_after_exceeded(retry_after):
                return _Decision(
                    'fallback',
                    detail=(
                        f'Retry-After {retry_after} 秒超过等待上限 '
                        f'{policy.max_retry_after} 秒，转备用厂商'
                    ),
                )

        # 剩余时间不足 1 秒：不再发起重试，直接 504 UPSTREAM_TIMEOUT
        # （这一条优先于重试次数判定：时限不足时统一对外 504）
        if remaining < policy.min_remaining_budget:
            return _Decision(
                'timeout',
                detail=(
                    f'路由剩余时限 {remaining:.3f} 秒不足 '
                    f'{policy.min_remaining_budget} 秒，停止重试'
                ),
            )

        # 重试次数用尽：把最后一次的上游错误原样抛给调用方
        if attempt_no >= policy.max_attempts:
            return _Decision('raise', detail=classification.reason)

        wait = policy.compute_backoff(attempt_no - 1)
        if classification.retry_after is not None:
            wait = max(wait, policy.wait_for_retry_after(classification.retry_after))

        # 等完这一轮就不够 1 秒了：不睡这一觉，直接 504
        if remaining - wait < policy.min_remaining_budget:
            return _Decision(
                'timeout',
                detail=(
                    f'等待 {wait:.3f} 秒后剩余时限将不足 '
                    f'{policy.min_remaining_budget} 秒，停止重试'
                ),
            )
        return _Decision('wait', wait=wait, detail=classification.reason)
