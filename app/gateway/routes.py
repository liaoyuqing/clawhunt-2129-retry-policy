"""功能路由配置：重试参数与路由级总时限的来源。

需求原文：「参数从功能路由读取：max_retries（默认 2）、基础间隔 500 毫秒、
指数退避加全抖动、单次间隔上限 4 秒」「总时限用路由的 timeout_ms 贯穿所有尝试」。

路由表从配置文件读取，文件路径由环境变量给出；配置文件里只有参数，不含任何地址与密钥。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True)
class RouteConfig:
    """一个功能路由的重试与超时参数。"""

    route: str
    timeout_ms: int
    max_retries: int | None = None
    base_interval_ms: int | None = None
    max_interval_ms: int | None = None
    max_retry_after_ms: int | None = None
    streaming: bool = False

    @property
    def timeout_seconds(self) -> float:
        return round(self.timeout_ms / 1000.0, 3)

    def max_retries_or_default(self, default: int) -> int:
        return default if self.max_retries is None else int(self.max_retries)

    def base_interval_or_default(self, default: float) -> float:
        return default if self.base_interval_ms is None else self.base_interval_ms / 1000.0

    def max_interval_or_default(self, default: float) -> float:
        return default if self.max_interval_ms is None else self.max_interval_ms / 1000.0

    def max_retry_after_or_default(self, default: float) -> float:
        return default if self.max_retry_after_ms is None else self.max_retry_after_ms / 1000.0

    @classmethod
    def from_mapping(cls, route: str, data: Mapping[str, Any]) -> "RouteConfig":
        timeout_ms = data.get("timeout_ms")
        if timeout_ms is None:
            raise ValueError(f"路由 {route} 缺少 timeout_ms")
        return cls(
            route=route,
            timeout_ms=int(timeout_ms),
            max_retries=None if data.get("max_retries") is None else int(data["max_retries"]),
            base_interval_ms=None if data.get("base_interval_ms") is None else int(data["base_interval_ms"]),
            max_interval_ms=None if data.get("max_interval_ms") is None else int(data["max_interval_ms"]),
            max_retry_after_ms=None if data.get("max_retry_after_ms") is None else int(data["max_retry_after_ms"]),
            streaming=bool(data.get("streaming", False)),
        )


def load_routes(path: str | Path) -> dict[str, RouteConfig]:
    """从 YAML 或 JSON 文件读取路由表。

    文件结构：

    .. code-block:: yaml

        routes:
          chat_completion:
            timeout_ms: 30000
            max_retries: 2
            base_interval_ms: 500
            max_interval_ms: 4000
            max_retry_after_ms: 10000
    """
    file_path = Path(path)
    raw = file_path.read_text(encoding="utf-8")
    if file_path.suffix.lower() in {".yaml", ".yml"}:
        import yaml

        data = yaml.safe_load(raw) or {}
    else:
        import json

        data = json.loads(raw)
    routes = data.get("routes", data) if isinstance(data, Mapping) else {}
    result: dict[str, RouteConfig] = {}
    for name, value in routes.items():
        if not isinstance(value, Mapping):
            continue
        result[name] = RouteConfig.from_mapping(str(name), value)
    return result
