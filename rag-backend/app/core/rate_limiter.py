"""滑动窗口限流器（进程内实现，单实例；多实例需网关层限流或改用分布式存储）。"""
from __future__ import annotations

import threading
import time
from collections import deque
from functools import wraps
from typing import Any, Callable

from fastapi import Request

from app.core.exceptions import BizError


class MemoryRateLimiter:
    """进程内滑动窗口限流器。

    除按窗口清理当前 key 的过期时间戳外，还会定期清理长期不活跃的桶并按上限淘汰，
    避免高基数来源（例如伪造/轮换 IP）导致 ``_buckets`` 无限增长。
    多进程/多实例部署时各进程独立计数，需在网关层限流或换分布式实现。
    """

    _PRUNE_EVERY_CALLS = 256
    _MIN_STALE_SECONDS = 300.0

    def __init__(self, max_buckets: int = 10_000) -> None:
        self._buckets: dict[str, deque[float]] = {}
        self._bucket_windows: dict[str, int] = {}
        self._lock = threading.Lock()
        self._max_buckets = max(1, max_buckets)
        self._calls = 0

    def is_allowed(self, key: str, max_calls: int, window_sec: int = 60) -> bool:
        now = time.time()
        with self._lock:
            self._calls += 1
            if self._calls % self._PRUNE_EVERY_CALLS == 0:
                self._prune_stale(now)
            q = self._buckets.get(key)
            if q is None:
                q = deque()
                self._buckets[key] = q
            self._bucket_windows[key] = window_sec
            # 清理窗口外的旧记录
            while q and q[0] <= now - window_sec:
                q.popleft()
            if len(q) >= max_calls:
                return False
            q.append(now)
            if len(self._buckets) > self._max_buckets:
                self._prune_stale(now)
            return True

    def _prune_stale(self, now: float) -> None:
        stale_keys = [
            key
            for key, q in self._buckets.items()
            if not q or now - q[-1] > max(self._MIN_STALE_SECONDS, self._bucket_windows.get(key, 60))
        ]
        for key in stale_keys:
            self._buckets.pop(key, None)
            self._bucket_windows.pop(key, None)
        excess = len(self._buckets) - self._max_buckets
        if excess > 0:
            oldest = sorted(
                self._buckets.items(),
                key=lambda item: item[1][-1] if item[1] else float("-inf"),
            )
            for key, _ in oldest[:excess]:
                self._buckets.pop(key, None)
                self._bucket_windows.pop(key, None)


limiter = MemoryRateLimiter()


def rate_limit(max_calls: int, window_sec: int = 60, key_builder: Callable[[Request, Any], str] | None = None):
    """装饰器：对接口限流。默认 key = client_ip + endpoint。"""

    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            request: Request | None = kwargs.get("request")
            # 也可能在 args 里找 Request
            if request is None:
                for a in args:
                    if isinstance(a, Request):
                        request = a
                        break
            if request is None:
                return await func(*args, **kwargs)
            client_host = request.client.host if request.client else "unknown"
            key = f"{client_host}:{request.url.path}"
            if key_builder:
                key = key_builder(request, kwargs)
            if not limiter.is_allowed(key, max_calls, window_sec):
                raise BizError(f"请求过于频繁，请稍后重试（{max_calls}次/{window_sec}秒）",
                               code=42900, http_status=429)
            return await func(*args, **kwargs)

        return wrapper

    return decorator
