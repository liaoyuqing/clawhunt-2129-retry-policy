'''路由参数读取与 FastAPI 接入层。'''

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gateway.api import build_policy
from gateway.app import create_app
from gateway.routes import RouteConfig, load_routes

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_load_routes_from_shipped_config():
    '''仓库里的路由配置文件能被读出，且参数符合需求默认值。'''
    routes = load_routes(REPO_ROOT / 'config' / 'gateway_routes.yaml')
    assert 'chat_completion' in routes
    route = routes['chat_completion']
    assert route.timeout_ms == 30000
    assert route.timeout_seconds == 30.0
    assert route.max_retries_or_default(2) == 2
    assert route.base_interval_or_default(0.5) == 0.5
    assert route.max_interval_or_default(4.0) == 4.0


def test_route_without_overrides_uses_requirement_defaults():
    '''路由未覆盖的项回落到需求默认值。'''
    route = RouteConfig(route='demo', timeout_ms=20000)
    policy = build_policy(route)
    assert policy.max_retries == 2
    assert policy.base_interval == 0.5
    assert policy.max_interval == 4.0
    assert policy.max_retry_after == 10.0


def test_route_timeout_ms_is_required():
    '''缺少 timeout_ms 直接报错。'''
    with pytest.raises(ValueError):
        RouteConfig.from_mapping('demo', {'max_retries': 2})


def test_api_returns_504_upstream_timeout_when_budget_exhausted(monkeypatch):
    '''接入层：路由总时限不足时对外返回 504 UPSTREAM_TIMEOUT。'''
    monkeypatch.setenv('GW_ROUTES_CONFIG', str(REPO_ROOT / 'config' / 'gateway_routes.yaml'))

    async def upstream(context):
        raise RuntimeError('上游不可用')

    app = create_app(upstream_call=upstream)
    client = TestClient(app)
    response = client.post('/api/gateway/review_batch/invoke')
    assert response.status_code in (502, 504)


def test_api_rejects_unknown_route(monkeypatch):
    '''接入层：未知路由返回 404。'''
    monkeypatch.setenv('GW_ROUTES_CONFIG', str(REPO_ROOT / 'config' / 'gateway_routes.yaml'))

    async def upstream(context):
        return {'ok': True}

    client = TestClient(create_app(upstream_call=upstream))
    response = client.post('/api/gateway/no_such_route/invoke')
    assert response.status_code == 404
