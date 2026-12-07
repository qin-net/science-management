"""Stateless HMAC password-reset tokens (AUDIT-11). Standard library only.

The secret is read from ``PASSWORD_RESET_SECRET`` at request time, so tests and operators can
change it without editing ``config.py``. An empty secret disables the feature (503 at the API
layer); this module never invents a default secret.

A token binds the user id, the first characters of the current password hash and the issue
time. Changing the password therefore invalidates every outstanding token. Used token digests
are kept in a bounded process-local set so a token cannot be replayed within one process.
Multiple API workers each have their own set; a shared store would be needed for strict
cross-worker single use (documented limitation).

The request endpoint is rate limited per normalised email address with a bounded, process-local
fixed window. Confirm is intentionally not rate limited in-process: a reset token is a 256-bit
HMAC and expires after 30 minutes, so guessing is not feasible, and the endpoint only acts on a
token that already passed signature and replay checks.
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from collections import deque
from datetime import UTC, datetime
from urllib.parse import quote

from researchos.config import get_settings
from researchos.notification_worker import DeliveryError, send_email

log = logging.getLogger("researchos.auth.password_reset")

RESET_TTL_SECONDS = 30 * 60
# Abuse bound for the unauthenticated request endpoint: at most five reset emails for the same
# normalised address per window. Per-process like the used-token set; a shared store is the
# documented multi-worker limitation. Both known and unknown addresses are counted, so the
# limit itself cannot be used to enumerate accounts. The address table is capped so a flood of
# distinct addresses cannot grow it without bound.
RESET_REQUESTS_PER_WINDOW = 5
RESET_REQUEST_WINDOW_SECONDS = 15 * 60
MAX_TRACKED_RESET_ADDRESSES = 10_000
_request_lock = threading.Lock()
_request_windows: dict[str, deque[float]] = {}
# Argon2's encoded hash starts with the same algorithm/parameter header for every row, so a
# longer prefix is needed to include the per-user salt and actually bind the token to the
# current password. The value is not used as a credential.
PASSWORD_HASH_PREFIX = 64
MAX_USED_TOKENS = 10_000


class ResetTokenError(Exception):
    """The token is missing, malformed, tampered with, expired or already used."""


def reset_secret() -> str:
    return (os.environ.get("PASSWORD_RESET_SECRET") or "").strip()


def reset_available() -> bool:
    return bool(reset_secret())


def allow_request(email: str) -> bool:
    """Count one reset request for an address, whether or not the account exists."""
    key = email.strip().lower()
    now = time.monotonic()
    with _request_lock:
        if key not in _request_windows and len(_request_windows) >= MAX_TRACKED_RESET_ADDRESSES:
            # Bounded memory under a flood of distinct addresses. An evicted address starts a
            # fresh window, which is an acceptable trade-off for staying available.
            _request_windows.pop(next(iter(_request_windows)))
        window = _request_windows.setdefault(key, deque())
        while window and window[0] <= now - RESET_REQUEST_WINDOW_SECONDS:
            window.popleft()
        if len(window) >= RESET_REQUESTS_PER_WINDOW:
            return False
        window.append(now)
        return True


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _sign(secret: str, payload: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).digest()
    return _b64encode(digest)


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_token(user) -> tuple[str, datetime]:
    """Return ``(token, expires_at)`` for this user's current password."""
    secret = reset_secret()
    if not secret:
        raise ResetTokenError("password reset is not configured")
    issued_at = int(time.time())
    payload = {
        "uid": str(user.id),
        "pp": user.password_hash[:PASSWORD_HASH_PREFIX],
        "iat": issued_at,
        "nonce": secrets.token_urlsafe(16),
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    token = f"{_b64encode(raw)}.{_sign(secret, raw)}"
    return token, datetime.fromtimestamp(issued_at + RESET_TTL_SECONDS, UTC)


def decode_token(token: str) -> dict:
    """Verify signature, age and replay state; return the bound claims."""
    secret = reset_secret()
    if not secret:
        raise ResetTokenError("password reset is not configured")
    if not token or len(token) > 4096 or token.count(".") != 1:
        raise ResetTokenError("malformed token")
    encoded, signature = token.split(".", 1)
    try:
        raw = _b64decode(encoded)
        expected = _sign(secret, raw)
    except (ValueError, TypeError) as exc:
        raise ResetTokenError("malformed token") from exc
    if not hmac.compare_digest(expected, signature):
        raise ResetTokenError("bad signature")
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ResetTokenError("malformed token") from exc
    if not isinstance(payload, dict):
        raise ResetTokenError("malformed token")
    uid, prefix, issued = payload.get("uid"), payload.get("pp"), payload.get("iat")
    if not isinstance(uid, str) or not isinstance(prefix, str) or not isinstance(issued, int):
        raise ResetTokenError("malformed token")
    now = int(time.time())
    if issued > now + 60 or now - issued > RESET_TTL_SECONDS:
        raise ResetTokenError("expired token")
    with _used_lock:
        _prune_used(now)
        if _token_digest(token) in _used_tokens:
            raise ResetTokenError("token already used")
    return payload


_used_lock = threading.Lock()
_used_tokens: dict[str, int] = {}


def _prune_used(now: int) -> None:
    if len(_used_tokens) <= MAX_USED_TOKENS:
        return
    expired = [digest for digest, expires in _used_tokens.items() if expires <= now]
    for digest in expired:
        _used_tokens.pop(digest, None)
    # A flood of live tokens must still stay bounded: drop the oldest arbitrary entries.
    while len(_used_tokens) > MAX_USED_TOKENS:
        _used_tokens.pop(next(iter(_used_tokens)))


def consume_token(token: str) -> dict:
    """Verify the token and mark it used in one process-local critical section."""
    payload = decode_token(token)
    now = int(time.time())
    with _used_lock:
        digest = _token_digest(token)
        if digest in _used_tokens:
            raise ResetTokenError("token already used")
        _used_tokens[digest] = now + RESET_TTL_SECONDS
    return payload


def reset_link(token: str) -> str:
    base = (os.environ.get("PASSWORD_RESET_PUBLIC_URL") or "/login").strip()
    separator = "&" if "?" in base else "?"
    return f"{base}{separator}reset_token={quote(token)}"


def send_password_reset_email(email: str, token: str) -> bool:
    """Send the reset link only when SMTP is configured. Delivery failures are logged, never
    surfaced to the caller (the request endpoint always looks identical)."""
    link = reset_link(token)
    body = (
        "有人请求重置 ResearchOS 账号密码。\n\n"
        f"在 30 分钟内打开此链接设置新密码：\n{link}\n\n"
        "如果这不是你发起的请求，可以忽略这封邮件，密码不会改变。"
    )
    try:
        return send_email(get_settings(), email, "ResearchOS 密码重置", body)
    except DeliveryError as error:
        log.warning("password reset email was not delivered: %s", type(error).__name__)
        return False
