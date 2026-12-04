"""Small token-based Redis leases.

``SET key token NX PX ttl`` gives a crash-safe expiry. Every mutation of an existing lease
uses a Lua compare-and-delete/compare-and-expire script, so a worker that lost its lease
can never release or extend the next owner's lease.
"""

from __future__ import annotations

import uuid

from researchos import redis_client
from researchos.config import Settings, get_settings

RELEASE_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""

RENEW_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('pexpire', KEYS[1], ARGV[2])
end
return 0
"""


class RedisLease:
    """A namespaced set of token-owned leases backed by one Redis client."""

    def __init__(self, client, settings: Settings | None = None) -> None:
        self.client = client
        self.settings = settings or get_settings()

    def _key(self, kind: str, identifier: str) -> str:
        return redis_client.key(self.settings, "lock", kind, identifier)

    def acquire(
        self,
        kind: str,
        identifier: str,
        ttl_seconds: float | None = None,
        *,
        token: str | None = None,
    ) -> str | None:
        """Return the owned token, or ``None`` when another owner holds the lease."""
        ttl = self.settings.redis_lock_ttl_seconds if ttl_seconds is None else ttl_seconds
        owned = token or uuid.uuid4().hex
        acquired = self.client.set(
            self._key(kind, identifier),
            owned,
            nx=True,
            px=max(1, int(float(ttl) * 1000)),
        )
        return owned if acquired else None

    def renew(
        self, kind: str, identifier: str, token: str, ttl_seconds: float | None = None
    ) -> bool:
        ttl = self.settings.redis_lock_ttl_seconds if ttl_seconds is None else ttl_seconds
        result = self.client.eval(
            RENEW_SCRIPT,
            1,
            self._key(kind, identifier),
            token,
            max(1, int(float(ttl) * 1000)),
        )
        return bool(result)

    def release(self, kind: str, identifier: str, token: str) -> bool:
        """Delete only when ``token`` still owns the lease."""
        result = self.client.eval(RELEASE_SCRIPT, 1, self._key(kind, identifier), token)
        return bool(result)


def get_lease(settings: Settings | None = None) -> RedisLease | None:
    """Return a lease helper when Redis is configured and usable, else ``None``."""
    settings = settings or get_settings()
    client = redis_client.get_client(settings)
    if client is None:
        return None
    return RedisLease(client, settings)
