'''FastAPI 应用装配。

上游调用实现通过 app.state.upstream_call 注入（依赖其他工单的接口用桩或 mock 先行）。
'''

from __future__ import annotations

from typing import Any, Awaitable, Callable

from fastapi import FastAPI

from .api import router
from .settings import Settings


def create_app(upstream_call: Callable[..., Awaitable[Any]] | None = None) -> FastAPI:
    '''创建应用。

    :param upstream_call: 可选的桩实现，签名 async (AttemptContext) -> Any。
    '''
    settings = Settings.from_env()
    app = FastAPI(
        title='会员空间平台 · 模型网关（重试策略）',
        version='1.0.0',
    )
    if upstream_call is not None:
        app.state.upstream_call = upstream_call
    app.include_router(router)

    @app.get('/healthz')
    async def healthz() -> dict[str, Any]:
        return {
            'status': 'ok',
            'routes_config': settings.routes_config_path,
        }

    return app


app = create_app()
