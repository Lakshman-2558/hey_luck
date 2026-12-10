"""Lightweight, zero-dependency sliding-window rate limiter for HTTP and WebSocket endpoints."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Callable

from fastapi import HTTPException, Request, status

from backend.core.config import get_settings


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter."""

    def __init__(self, max_keys: int = 2048) -> None:
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._max_keys = max_keys

    def check(self, key: str, *, limit: int, window_seconds: float) -> tuple[bool, int]:
        """Record an event if under ``limit`` within ``window_seconds``.

        Returns ``(allowed, retry_after_seconds)``.
        """
        if limit <= 0 or window_seconds <= 0:
            return True, 0

        now = time.monotonic()
        cutoff = now - window_seconds

        with self._lock:
            if len(self._buckets) >= self._max_keys and key not in self._buckets:
                # Evict stale buckets first, then least-recently-used active bucket
                stale = [k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff]
                for k in stale:
                    del self._buckets[k]
                if len(self._buckets) >= self._max_keys:
                    oldest_key = min(
                        self._buckets,
                        key=lambda k: self._buckets[k][-1] if self._buckets[k] else 0.0,
                    )
                    del self._buckets[oldest_key]

            dq = self._buckets.get(key)
            if dq is None:
                dq = deque()
                self._buckets[key] = dq

            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= limit:
                retry_after = max(1, math.ceil(dq[0] + window_seconds - now))
                return False, retry_after

            dq.append(now)
            return True, 0

    def reset(self) -> None:
        """Clear all recorded rate-limit windows (used in tests)."""
        with self._lock:
            self._buckets.clear()


_global_rate_limiter = SlidingWindowRateLimiter()


def get_rate_limiter() -> SlidingWindowRateLimiter:
    """Return the process-wide SlidingWindowRateLimiter."""
    return _global_rate_limiter


def reset_rate_limiter() -> None:
    """Reset the global rate limiter state (used in tests)."""
    _global_rate_limiter.reset()


def rate_limit_dependency(
    bucket: str,
    *,
    setting_attr: str,
    default_limit: int,
    window_seconds: float = 60.0,
) -> Callable[[Request], None]:
    """Build a FastAPI dependency enforcing configurable per-client-IP rate limits."""

    def _check(request: Request) -> None:
        settings = get_settings()
        if not getattr(settings, "rate_limit_enabled", True):
            return

        limit = int(getattr(settings, setting_attr, default_limit))
        client_ip = request.client.host if request.client else "unknown"
        key = f"http:{bucket}:{client_ip}"
        allowed, retry_after = get_rate_limiter().check(
            key, limit=limit, window_seconds=window_seconds
        )
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded for {bucket}. Retry after {retry_after}s.",
                headers={"Retry-After": str(retry_after)},
            )

    return _check


def check_ws_message_rate_limit(connection_key: str) -> tuple[bool, int]:
    """Enforce configurable per-second rate limiting on WebSocket messages."""
    settings = get_settings()
    if not getattr(settings, "rate_limit_enabled", True):
        return True, 0

    limit = int(getattr(settings, "rate_limit_ws_messages_per_second", 30))
    return get_rate_limiter().check(
        f"ws:{connection_key}", limit=limit, window_seconds=1.0
    )
