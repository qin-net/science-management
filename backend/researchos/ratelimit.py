"""Per-user rate limiting with an optional Redis sliding window.

When ``REDIS_URL`` is set the window is shared by every process. An unavailable Redis is
logged and treated as degraded: the in-process limiter keeps the endpoint available rather
than failing every request. Without Redis this is exactly the previous process-local
behaviour.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import deque

from researchos import redis_client
from researchos.config import Settings, get_settings

log = logging.getLogger("researchos.ratelimit")

SLIDING_WINDOW_SCRIPT = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
    return 0
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, window)
return 1
"""


class InProcessLimiter:
    """Per-user fixed window for one process. The fallback when Redis is disabled."""

    def __init__(self) -> None:
        self._seen: dict[tuple[uuid.UUID, str], deque[float]] = {}
        self._lock = threading.Lock()

    def allow(
        self, user_id: uuid.UUID, action: str, limit: int, window: float
    ) -> bool:
        now = time.monotonic()
        with self._lock:
            queue = self._seen.setdefault((user_id, action), deque())
            while queue and queue[0] <= now - window:
                queue.popleft()
            if len(queue) >= limit:
                return False
            queue.append(now)
            return True


class RateLimiter:
    """Choose Redis when configured, otherwise the process-local window."""

    def __init__(self) -> None:
        self._fallback = InProcessLimiter()

    def allow(
        self,
        user_id: uuid.UUID,
        action: str,
        limit: int,
        window: float,
    ) -> bool:
        settings = get_settings()
        if not settings.redis_url.strip():
            return self._fallback.allow(user_id, action, limit, window)
        client = redis_client.get_client(settings)
        if client is None:
            return self._fallback.allow(user_id, action, limit, window)
        key = redis_client.key(settings, "ratelimit", user_id, action)
        now = int(time.time() * 1000)
        try:
            allowed = client.eval(
                SLIDING_WINDOW_SCRIPT,
                1,
                key,
                now,
                max(1, int(float(window) * 1000)),
                max(1, int(limit)),
                uuid.uuid4().hex,
            )
        except Exception as error:
            log.warning("redis rate limiter unavailable (%s)", type(error).__name__)
            return self._fallback.allow(user_id, action, limit, window)
        return bool(allowed)


def limits(settings: Settings | None = None) -> tuple[int, float]:
    settings = settings or get_settings()
    return settings.redis_rate_limit_requests, settings.redis_rate_limit_window_seconds
