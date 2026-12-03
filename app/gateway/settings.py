'''运行参数：只从环境变量读取。

仓库里不出现任何地址、口令或密钥；变量名与默认值集中在这里。
'''

from __future__ import annotations

import os
from dataclasses import dataclass


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value or default


@dataclass(frozen=True)
class Settings:
    '''模型网关的运行参数。'''

    routes_config_path: str
    api_token: str | None = None
    upstream_connect_timeout_ms: int = 5000
    call_log_path: str | None = None

    @classmethod
    def from_env(cls) -> 'Settings':
        return cls(
            routes_config_path=_env(
                'GW_ROUTES_CONFIG', 'config/gateway_routes.yaml'
            ) or 'config/gateway_routes.yaml',
            api_token=_env('GW_API_TOKEN'),
            upstream_connect_timeout_ms=int(
                _env('GW_UPSTREAM_CONNECT_TIMEOUT_MS', '5000') or '5000'
            ),
            call_log_path=_env('GW_CALL_LOG_PATH'),
        )
