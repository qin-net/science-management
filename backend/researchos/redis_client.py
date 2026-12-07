"""Optional Redis client for coordination, rate limiting and short-lived caches.

``REDIS_URL`` empty disables Redis completely; PostgreSQL stays the source of truth for
jobs, leases and notification delivery. Credentials in the URL are never logged or returned
by :func:`health`, which only reports a status word and an exception type.
"""

from __future__ import annotations

import logging
import threading

from researchos.config import Settings, get_settings

log = logging.getLogger("researchos.redis")

_lock = threading.Lock()
_client = None
_client_url = ""
# The type of the last construction failure, so /health can say what went wrong without
# echoing the URL or the exception message.
_client_error = ""


def _redis_module():
    try:
        import redis
    except ImportError:  # pragma: no cover - the redis extra is optional
        return None
    return redis


def build_client(url: str):
    """Build a redis-py client. Replaced by tests with a fakeredis instance."""
    redis = _redis_module()
    if redis is None:
        raise RuntimeError("the optional redis package is not installed")
    return redis.Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=0.5,
        socket_timeout=0.5,
        retry_on_timeout=False,
    )


def get_client(settings: Settings | None = None):
    """Return the shared client, or ``None`` when Redis is disabled or unavailable.

    A construction failure is treated as unavailable so callers can fall back to the
    database or in-process path instead of failing the request.
    """
    global _client, _client_url, _client_error
    settings = settings or get_settings()
    url = settings.redis_url.strip()
    if not url:
        return None
    with _lock:
        if _client is not None and _client_url == url:
            return _client
        try:
            _client = build_client(url)
        except Exception as error:  # malformed URL, missing extra, ...
            _client = None
            _client_url = ""
            _client_error = type(error).__name__
            log.warning("redis client unavailable (%s)", _client_error)
            return None
        _client_error = ""
        _client_url = url
        return _client


def reset_client() -> None:
    """Drop the shared client. Used by tests and after a configuration change."""
    global _client, _client_url, _client_error
    with _lock:
        if _client is not None:
            try:
                _client.close()
            except Exception as error:  # pragma: no cover - close is best effort
                log.debug("redis client close failed (%s)", type(error).__name__)
        _client = None
        _client_url = ""
        _client_error = ""


def key(settings: Settings | None, *parts: object) -> str:
    settings = settings or get_settings()
    prefix = (settings.redis_prefix or "researchos").strip().strip(":")
    prefix = prefix or "researchos"
    return ":".join([prefix, *(str(part) for part in parts)])


def state(settings: Settings | None = None) -> str:
    """A safe word for startup logs: ``enabled`` or ``disabled``."""
    settings = settings or get_settings()
    return "enabled" if settings.redis_url.strip() else "disabled"


def health(settings: Settings | None = None) -> dict[str, str]:
    """Probe Redis without exposing the URL, host or credentials."""
    settings = settings or get_settings()
    if not settings.redis_url.strip():
        return {"status": "disabled"}
    client = get_client(settings)
    if client is None:
        error = _client_error or "client unavailable"
        detail = f"unreachable ({error})" if _client_error else error
        return {"status": "failed", "detail": detail}
    try:
        client.ping()
    except Exception as error:
        log.warning("redis health check failed (%s)", type(error).__name__)
        return {"status": "failed", "detail": f"unreachable ({type(error).__name__})"}
    return {"status": "ok"}
