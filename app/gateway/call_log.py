"""调用日志：每次尝试一条记录，attempt_no 从 1 递增。

同一次逻辑请求的所有尝试共用一个 request_id。
"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable


@dataclass(frozen=True)
class AttemptRecord:
    """一次上游调用的日志记录。"""

    request_id: str
    attempt_no: int
    route: str
    outcome: str
    started_at: float
    elapsed: float
    status_code: int | None = None
    error_kind: str | None = None
    error_code: str | None = None
    retryable: bool | None = None
    reason: str | None = None
    wait_before: float | None = None
    remaining_budget: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class CallLog:
    """内存调用日志：按 attempt_no 顺序保存，便于测试断言。"""

    def __init__(self) -> None:
        self._records: list[AttemptRecord] = []
        self._lock = threading.Lock()

    def append(self, record: AttemptRecord) -> AttemptRecord:
        with self._lock:
            self._records.append(record)
        return record

    def records(self) -> list[AttemptRecord]:
        with self._lock:
            return list(self._records)

    def attempt_nos(self, request_id: str | None = None) -> list[int]:
        """返回 attempt_no 序列（可按 request_id 过滤）。"""
        return [
            r.attempt_no
            for r in self.records()
            if request_id is None or r.request_id == request_id
        ]

    def for_request(self, request_id: str) -> list[AttemptRecord]:
        return [r for r in self.records() if r.request_id == request_id]

    def __len__(self) -> int:
        return len(self.records())


class JsonlCallLogWriter:
    """把调用日志按 JSON Lines 追加落盘。

    路径来自调用方（生产环境从环境变量读），本模块不内置任何地址。
    """

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def write(self, records: Iterable[AttemptRecord]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record.to_dict(), ensure_ascii=False) + "\n")

    def write_one(self, record: AttemptRecord) -> None:
        self.write([record])
