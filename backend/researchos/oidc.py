"""OpenID Connect relying party for Keycloak-compatible providers (AUDIT-11).

Authlib supplies the PKCE and JOSE/ID-token primitives. Network calls go through httpx so a
test can inject ``httpx.MockTransport``: no test ever talks to a real identity provider.

Nothing here is imported by the application unless OIDC is enabled, and the Authlib imports
are lazy, so a deployment without the ``oidc`` extra keeps working with password accounts.
"""

from __future__ import annotations

import base64
import json
import secrets
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

from researchos.config import get_settings
from researchos.errors import ApiError

try:  # authlib may route its token call through the httpx2 transport
    import httpx2 as _httpx2
except ImportError:  # pragma: no cover - httpx2 is an optional transitive dependency
    _httpx2 = None  # type: ignore[assignment]

_HTTP_ERRORS = (httpx.HTTPError, OSError) + ((_httpx2.HTTPError,) if _httpx2 else ())

# Symmetric algorithms and ``none`` are deliberately absent: a JWKS publication only carries
# public keys, so accepting them would let a forged token pass.
SUPPORTED_ID_TOKEN_ALGORITHMS = {
    "RS256",
    "RS384",
    "RS512",
    "PS256",
    "PS384",
    "PS512",
    "ES256",
    "ES384",
    "ES512",
    "EdDSA",
}

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def http_client(**kwargs: Any) -> httpx.Client:
    """Build the client used for discovery, JWKS and (indirectly) token calls.

    Kept as a module-level factory so tests can replace it with one carrying a
    ``MockTransport`` without touching application code.
    """
    timeout = kwargs.pop("timeout", get_settings().oidc_http_timeout_seconds)
    kwargs.setdefault("follow_redirects", False)
    return httpx.Client(timeout=timeout, **kwargs)


def oauth_client(**kwargs: Any) -> Any:
    """Build the Authlib OAuth2 client that performs the authorization-code exchange."""
    try:
        from authlib.integrations.httpx_client import OAuth2Client
    except ImportError as exc:  # pragma: no cover - only without the optional extra
        raise ApiError(
            503,
            "oidc_unavailable",
            "OIDC support is not installed; install the 'oidc' extra",
        ) from exc
    kwargs.setdefault("timeout", get_settings().oidc_http_timeout_seconds)
    return OAuth2Client(**kwargs)


def _authlib() -> tuple[Any, Any, Any]:
    try:
        from authlib.jose import JsonWebKey, jwt
        from authlib.oauth2.rfc7636 import create_s256_code_challenge
    except ImportError as exc:  # pragma: no cover - only without the optional extra
        raise ApiError(
            503,
            "oidc_unavailable",
            "OIDC support is not installed; install the 'oidc' extra",
        ) from exc
    return JsonWebKey, jwt, create_s256_code_challenge


def new_state() -> str:
    return secrets.token_urlsafe(32)


def new_nonce() -> str:
    return secrets.token_urlsafe(32)


def new_code_verifier() -> str:
    # RFC 7636 allows 43-128 characters from the unreserved set.
    return secrets.token_urlsafe(64)


def code_challenge(verifier: str) -> str:
    _, _, create = _authlib()
    return create(verifier)


def _require_secure_endpoint(url: str, name: str) -> None:
    parts = urlsplit(url)
    if parts.scheme == "https":
        return
    # Local Keycloak development is the only plain-HTTP exception.
    if parts.scheme == "http" and (parts.hostname or "") in _LOOPBACK_HOSTS:
        return
    raise ApiError(
        502,
        "oidc_discovery_invalid",
        f"the identity provider advertised a non-HTTPS {name}",
    )


def discover(issuer: str) -> dict[str, Any]:
    """Fetch and validate the provider metadata document."""
    base = issuer.strip().rstrip("/")
    if not base:
        raise ApiError(503, "oidc_misconfigured", "OIDC_ISSUER is not configured")
    discovery_url = f"{base}/.well-known/openid-configuration"
    try:
        with http_client() as client:
            response = client.get(discovery_url, headers={"Accept": "application/json"})
    except _HTTP_ERRORS as exc:
        raise ApiError(
            502, "oidc_discovery_unavailable", "identity provider discovery failed"
        ) from exc
    if response.status_code != 200:
        raise ApiError(
            502,
            "oidc_discovery_unavailable",
            f"identity provider discovery returned HTTP {response.status_code}",
        )
    try:
        metadata = response.json()
    except ValueError as exc:
        raise ApiError(
            502, "oidc_discovery_invalid", "identity provider discovery was not JSON"
        ) from exc
    if not isinstance(metadata, dict):
        raise ApiError(
            502, "oidc_discovery_invalid", "identity provider discovery was not an object"
        )
    if str(metadata.get("issuer", "")).rstrip("/") != base:
        # A metadata document from a different realm would validate tokens for the wrong
        # issuer, so the exact string must match what the operator configured.
        raise ApiError(
            502,
            "oidc_discovery_invalid",
            "identity provider issuer does not match OIDC_ISSUER",
        )
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        value = metadata.get(key)
        if not isinstance(value, str) or not value:
            raise ApiError(
                502, "oidc_discovery_invalid", f"identity provider metadata has no {key}"
            )
        _require_secure_endpoint(value, key)
    return metadata


def authorization_url(
    metadata: dict[str, Any],
    *,
    client_id: str,
    redirect_uri: str,
    scopes: str,
    state: str,
    nonce: str,
    challenge: str,
) -> str:
    endpoint = metadata["authorization_endpoint"]
    query = urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": scopes,
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    separator = "&" if urlsplit(endpoint).query else "?"
    return f"{endpoint}{separator}{query}"


def exchange_code(
    metadata: dict[str, Any],
    *,
    code: str,
    redirect_uri: str,
    verifier: str,
    client_id: str,
    client_secret: str,
) -> dict[str, Any]:
    """Redeem the authorization code. OAuth codes are single-use at the provider."""
    try:
        from authlib.integrations.base_client.errors import OAuthError
    except ImportError as exc:  # pragma: no cover - only without the optional extra
        raise ApiError(
            503,
            "oidc_unavailable",
            "OIDC support is not installed; install the 'oidc' extra",
        ) from exc
    client = None
    try:
        client = oauth_client(
            client_id=client_id,
            client_secret=client_secret or None,
            token_endpoint_auth_method=("client_secret_post" if client_secret else "none"),
        )
        token = client.fetch_token(
            metadata["token_endpoint"],
            grant_type="authorization_code",
            code=code,
            redirect_uri=redirect_uri,
            code_verifier=verifier,
        )
    except (OAuthError, *_HTTP_ERRORS, ValueError, KeyError) as exc:
        # Never forward the provider's body: it can echo the client secret or code.
        raise ApiError(
            400, "oidc_token_exchange_failed", "the authorization code was rejected"
        ) from exc
    finally:
        if client is not None:
            client.close()
    if not isinstance(token, dict) or not token.get("id_token"):
        raise ApiError(
            400, "oidc_token_exchange_failed", "the token response has no ID token"
        )
    return dict(token)


def _fetch_jwks(jwks_uri: str) -> dict[str, Any]:
    try:
        with http_client() as client:
            response = client.get(jwks_uri, headers={"Accept": "application/json"})
    except _HTTP_ERRORS as exc:
        raise ApiError(
            502, "oidc_jwks_unavailable", "identity provider keys are unavailable"
        ) from exc
    if response.status_code != 200:
        raise ApiError(
            502,
            "oidc_jwks_unavailable",
            f"identity provider keys returned HTTP {response.status_code}",
        )
    try:
        key_set = response.json()
    except ValueError as exc:
        raise ApiError(502, "oidc_jwks_invalid", "identity provider keys were not JSON") from exc
    if not isinstance(key_set, dict) or not isinstance(key_set.get("keys"), list):
        raise ApiError(502, "oidc_jwks_invalid", "identity provider keys were malformed")
    return key_set


def _reject_unsupported_algorithm(id_token: str) -> None:
    # Check the unverified header before Authlib sees it, so ``none`` and HMAC tokens are
    # refused even if a future Authlib default changes. Signature verification still uses
    # the provider JWKS only.
    try:
        encoded = id_token.split(".", 1)[0]
        padding = "=" * (-len(encoded) % 4)
        header = json.loads(base64.urlsafe_b64decode(encoded + padding))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApiError(401, "oidc_id_token_invalid", "the ID token was malformed") from exc
    if not isinstance(header, dict) or header.get("alg") not in SUPPORTED_ID_TOKEN_ALGORITHMS:
        raise ApiError(401, "oidc_id_token_invalid", "the ID token algorithm is not allowed")


def validate_id_token(
    id_token: str,
    *,
    metadata: dict[str, Any],
    issuer: str,
    client_id: str,
    nonce: str,
) -> dict[str, Any]:
    """Verify the signature and every claim that matters for login."""
    JsonWebKey, jwt, _ = _authlib()
    _reject_unsupported_algorithm(id_token)
    key_set = _fetch_jwks(metadata["jwks_uri"])
    try:
        keys = JsonWebKey.import_key_set(key_set)
    except Exception as exc:  # noqa: BLE001 - malformed provider keys, not our bug
        raise ApiError(502, "oidc_jwks_invalid", "identity provider keys were malformed") from exc
    try:
        claims = jwt.decode(
            id_token,
            keys,
            claims_options={
                "iss": {"essential": True, "value": issuer.strip().rstrip("/")},
                "aud": {"essential": True, "value": client_id},
                "exp": {"essential": True},
                "sub": {"essential": True},
            },
        )
        claims.validate()
    except Exception as exc:  # noqa: BLE001 - Authlib raises several claim error types
        raise ApiError(
            401, "oidc_id_token_invalid", "the ID token could not be verified"
        ) from exc

    claims = dict(claims)
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject or len(subject) > 255:
        raise ApiError(401, "oidc_id_token_invalid", "the ID token has no subject")
    token_nonce = claims.get("nonce")
    if not isinstance(token_nonce, str) or not secrets.compare_digest(token_nonce, nonce):
        raise ApiError(401, "oidc_nonce_invalid", "the ID token nonce does not match")
    audience = claims.get("aud")
    # OIDC requires ``azp`` when the audience contains more than one value.
    if isinstance(audience, list) and len(audience) > 1 and claims.get("azp") != client_id:
        raise ApiError(401, "oidc_id_token_invalid", "the ID token authorized party is wrong")
    return claims
