"""TTL-bounded JSON cache for small, non-authorization reads.

Only deterministic user preferences are cached (never permissions or credentials). Every
write path invalidates the key explicitly and the entry also expires, so a missed
invalidation cannot keep stale data indefinitely.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from researchos import redis_client
from researchos.config import Settings, get_settings

log = logging.getLogger("researchos.redis")


def _key(settings: Settings, namespace: str, name: str) -> str:
    return redis_client.key(settings, "cache", namespace, name)


def get_json(
    namespace: str, name: str, settings: Settings | None = None
) -> Any | None:
    settings = settings or get_settings()
    client = redis_client.get_client(settings)
    if client is None:
        return None
    try:
        raw = client.get(_key(settings, namespace, name))
        return json.loads(raw) if raw is not None else None
    except Exception as error:
        log.warning("redis cache read failed (%s)", type(error).__name__)
        return None


def set_json(
    namespace: str,
    name: str,
    value: Any,
    ttl_seconds: float | None = None,
    settings: Settings | None = None,
) -> None:
    settings = settings or get_settings()
    client = redis_client.get_client(settings)
    if client is None:
        return
    ttl = settings.redis_cache_ttl_seconds if ttl_seconds is None else ttl_seconds
    try:
        client.set(
            _key(settings, namespace, name),
            json.dumps(value, ensure_ascii=False),
            ex=max(1, int(float(ttl))),
        )
    except Exception as error:
        log.warning("redis cache write failed (%s)", type(error).__name__)


def delete(namespace: str, name: str, settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    client = redis_client.get_client(settings)
    if client is None:
        return
    try:
        client.delete(_key(settings, namespace, name))
    except Exception as error:
        log.warning("redis cache invalidation failed (%s)", type(error).__name__)
