'''FastAPI 接入层：把 RetryExecutor 接到功能路由上。

对外语义：

* 上游失败且可重试但用尽次数 → 返回上游最后一个错误；
* 不可重试错误（400/401/403/CONTENT_FILTERED/上下文超长）→ 原样透出，不重试；
* 路由剩余时限不足 1 秒 → 返回 **504 UPSTREAM_TIMEOUT**；
* 429 的 Retry-After 超过 10 秒 → 返回 429 并带 fallback_required 标志，交编排层转备用厂商。
'''

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from .backoff import RetryPolicy
from .call_log import CallLog
from .errors import ProviderFallbackRequired, UpstreamTimeoutError
from .executor import RetryExecutor
from .routes import RouteConfig, load_routes
from .settings import Settings

router = APIRouter(prefix='/api/gateway', tags=['gateway'])


def get_settings() -> Settings:
    return Settings.from_env()


def get_routes(settings: Settings = Depends(get_settings)) -> dict[str, RouteConfig]:
    return load_routes(settings.routes_config_path)


def get_call_log() -> CallLog:
    '''每次请求一份独立调用日志（生产环境改为注入数据库写入器）。'''
    return CallLog()


def build_policy(route: RouteConfig) -> RetryPolicy:
    '''从功能路由读取重试参数；缺省项用需求默认值。'''
    return RetryPolicy(
        max_retries=route.max_retries_or_default(2),
        base_interval=route.base_interval_or_default(0.5),
        max_interval=route.max_interval_or_default(4.0),
        max_retry_after=route.max_retry_after_or_default(10.0),
    )


@router.post('/{route}/invoke')
async def invoke_route(
    route: str,
    request: Request,
    routes: dict[str, RouteConfig] = Depends(get_routes),
    call_log: CallLog = Depends(get_call_log),
) -> dict[str, Any]:
    '''按功能路由执行一次带重试的上游调用。

    上游实现由调用方以 upstream_call 依赖注入（见 README 的对接点）。
    '''
    config = routes.get(route)
    if config is None:
        raise HTTPException(status_code=404, detail=f'未知的功能路由：{route}')
    upstream_call = getattr(request.app.state, 'upstream_call', None)
    if upstream_call is None:
        raise HTTPException(status_code=503, detail='上游实现未装配')

    executor = RetryExecutor(build_policy(config), call_log=call_log)
    request_id = request.headers.get('X-Request-Id') or executor.new_request_id()
    try:
        result = await executor.execute(
            upstream_call,
            route=route,
            timeout_seconds=config.timeout_seconds,
            request_id=request_id,
        )
    except UpstreamTimeoutError as exc:
        raise HTTPException(status_code=504, detail={'code': exc.code, 'message': str(exc)})
    except ProviderFallbackRequired as exc:
        raise HTTPException(
            status_code=429,
            detail={'code': exc.code, 'message': str(exc), 'fallback_required': True},
        )
    except Exception as exc:
        code = getattr(exc, 'code', 'UPSTREAM_ERROR')
        status = getattr(exc, 'http_status', None) or 502
        raise HTTPException(status_code=status, detail={'code': code, 'message': str(exc)})
    return {
        'request_id': request_id,
        'route': route,
        'attempts': call_log.attempt_nos(request_id),
        'result': result,
    }
