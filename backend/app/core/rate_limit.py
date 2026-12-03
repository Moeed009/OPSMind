from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

import redis
from fastapi import HTTPException, Request, status

from app.core.config import Settings, get_settings

logger = logging.getLogger("opsmind.rate_limit")

_REDIS_RETRY_COOLDOWN_SECONDS = 30.0
_PRUNE_INTERVAL_SECONDS = 60.0
_MAX_BUCKETS_BEFORE_PRUNE = 1024


class FixedWindowRateLimiter:
    """Redis-backed fixed-window rate limiter with automatic pruning in-memory fallback."""

    def __init__(
        self,
        *,
        redis_client: Any | None = None,
        redis_url: str | None = None,
    ) -> None:
        self._explicit_redis = redis_client
        self._redis_client: Any | None = redis_client
        self._redis_url: str | None = redis_url
        self._redis_retry_after: float = 0.0
        self._lock = threading.Lock()
        # Maps bucket_key -> (count, expires_at_monotonic)
        self._buckets: dict[str, tuple[int, float]] = {}
        self._last_prune: float = time.monotonic()

    def reset_memory(self) -> None:
        with self._lock:
            self._buckets.clear()

    def _prune_expired_locked(self, now_mono: float) -> None:
        expired = [k for k, (_, exp) in self._buckets.items() if exp <= now_mono]
        for k in expired:
            self._buckets.pop(k, None)
        self._last_prune = now_mono

    def _check_memory(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        now_mono = time.monotonic()
        now_wall = time.time()
        window = max(1, window_seconds)
        window_id = int(now_wall // window)
        retry_after = max(1, int(window - (now_wall % window)))
        full_key = f"{key}:{window_id}"

        with self._lock:
            if (
                now_mono - self._last_prune >= _PRUNE_INTERVAL_SECONDS
                or len(self._buckets) >= _MAX_BUCKETS_BEFORE_PRUNE
            ):
                self._prune_expired_locked(now_mono)

            current = self._buckets.get(full_key)
            if current is None or current[1] <= now_mono:
                count = 1
                expires_at = now_mono + window + 5.0
            else:
                count = current[0] + 1
                expires_at = current[1]

            self._buckets[full_key] = (count, expires_at)
            return count <= limit, retry_after

    def _get_redis(self, settings: Settings) -> Any | None:
        if self._explicit_redis is not None:
            return self._explicit_redis
        # Under pytest without an explicit Redis mock, avoid slow TCP timeouts to local port 6379.
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return None

        now_mono = time.monotonic()
        if now_mono < self._redis_retry_after:
            return None

        target_url = self._redis_url or settings.redis_url
        if not target_url:
            return None

        with self._lock:
            if self._redis_client is None or self._redis_url != target_url:
                if self._redis_client is not None:
                    try:
                        self._redis_client.close()
                    except Exception:
                        pass
                self._redis_client = redis.Redis.from_url(
                    target_url,
                    socket_connect_timeout=0.5,
                    socket_timeout=0.5,
                )
                self._redis_url = target_url
            return self._redis_client

    def allow(
        self,
        scope: str,
        identifier: str,
        *,
        limit: int,
        window_seconds: int = 60,
        settings: Settings | None = None,
        fail_closed: bool = False,
    ) -> tuple[bool, int]:
        cfg = settings or get_settings()
        if not cfg.auth_rate_limit_enabled or limit <= 0:
            return True, 0

        pytest_test = os.environ.get("PYTEST_CURRENT_TEST", "")
        namespace = f"test:{pytest_test}:" if pytest_test and self._explicit_redis is None else ""
        base_key = f"rl:{namespace}{scope}:{identifier}"
        require_redis = fail_closed and cfg.environment.lower() == "production"

        client = self._get_redis(cfg)
        if client is not None:
            window = max(1, window_seconds)
            now_wall = time.time()
            window_id = int(now_wall // window)
            retry_after = max(1, int(window - (now_wall % window)))
            redis_key = f"{base_key}:{window_id}"
            try:
                count = int(client.incr(redis_key))
                if count == 1:
                    client.expire(redis_key, window + 5)
                return count <= limit, retry_after
            except Exception as exc:
                self._redis_retry_after = time.monotonic() + _REDIS_RETRY_COOLDOWN_SECONDS
                if require_redis:
                    logger.error("Redis rate limiter unavailable in production (fail-closed): %s", exc)
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Authentication rate limiter is temporarily unavailable",
                    ) from None
                logger.warning("Redis rate limiter unavailable, using in-memory fallback: %s", exc)
        elif require_redis:
            logger.error("Redis rate limiter not configured in production (fail-closed)")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Authentication rate limiter is temporarily unavailable",
            )

        return self._check_memory(base_key, limit, window_seconds)


auth_rate_limiter = FixedWindowRateLimiter()


def get_client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def enforce_rate_limit(
    request: Request,
    *,
    scope: str,
    limit: int,
    window_seconds: int = 60,
    identifier: str | None = None,
    settings: Settings | None = None,
    limiter: FixedWindowRateLimiter | None = None,
    fail_closed: bool = False,
) -> None:
    cfg = settings or get_settings()
    if not cfg.auth_rate_limit_enabled:
        return
    active_limiter = limiter or auth_rate_limiter
    subject = identifier if identifier is not None else get_client_ip(request)
    allowed, retry_after = active_limiter.allow(
        scope,
        subject,
        limit=limit,
        window_seconds=window_seconds,
        settings=cfg,
        fail_closed=fail_closed,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )
