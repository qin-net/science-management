"""OpenID Connect sign-in against a fake Keycloak-compatible provider.

The fake is an ``httpx.MockTransport``: discovery, JWKS and the token endpoint never leave
the process. The RSA key is generated per test, so every signature assertion is real.
"""

import hashlib
import secrets
import time
from base64 import urlsafe_b64encode
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

try:  # authlib 1.8+ prefers the httpx2 transport when it is installed
    import httpx2
except ImportError:  # pragma: no cover - legacy httpx-only environment
    httpx2 = None

from authlib.integrations.httpx_client import OAuth2Client
from authlib.jose import JsonWebKey, jwt
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select

from researchos import oidc
from researchos.db import session_factory
from researchos.main import app
from researchos.models import ExternalIdentity, OidcLoginState, User, Workspace
from tests.conftest import sign_up

ISSUER = "https://idp.test/realms/researchos"
CLIENT_ID = "researchos-client"
CLIENT_SECRET = "very-secret"
REDIRECT_URI = "http://testserver/api/v1/auth/oidc/callback"


def browser() -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


def _b64url(raw: bytes) -> str:
    return urlsafe_b64encode(raw).rstrip(b"=").decode()


def _response(request, status: int, **kwargs):
    """Return a response type matching the client that sent the request."""
    module = (
        httpx2
        if httpx2 is not None and type(request).__module__.startswith("httpx2")
        else httpx
    )
    return module.Response(status, **kwargs)


class FakeIdP:
    """A minimal but strict provider: one-time codes, PKCE and signed ID tokens."""

    def __init__(self) -> None:
        self.key = JsonWebKey.generate_key("RSA", 2048, is_private=True)
        self.untrusted_key = JsonWebKey.generate_key("RSA", 2048, is_private=True)
        self.codes: set[str] = set()
        self.used_codes: set[str] = set()
        self.nonce: str | None = None
        self.challenge: str | None = None
        self.claims_override: dict = {}
        self.sign_with: JsonWebKey | None = None
        self.requests: list[tuple[str, str]] = []

    def metadata(self) -> dict:
        return {
            "issuer": ISSUER,
            "authorization_endpoint": f"{ISSUER}/protocol/openid-connect/auth",
            "token_endpoint": f"{ISSUER}/protocol/openid-connect/token",
            "jwks_uri": f"{ISSUER}/protocol/openid-connect/certs",
        }

    def issue_code(self) -> str:
        code = f"code-{secrets.token_hex(8)}"
        self.codes.add(code)
        return code

    def public_jwks(self) -> dict:
        return {"keys": [self.key.as_dict(is_private=False)]}

    def claims(self) -> dict:
        claims = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "sub": "keycloak-subject-1",
            "email": "alice@example.com",
            "email_verified": True,
            "name": "Alice Researcher",
            "nonce": self.nonce,
            "iat": int(time.time()),
            "exp": int(time.time()) + 300,
        }
        claims.update(self.claims_override)
        return claims

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, str(request.url)))
        path = urlsplit(str(request.url)).path
        if path.endswith("/.well-known/openid-configuration"):
            return _response(request, 200, json=self.metadata())
        if path.endswith("/protocol/openid-connect/certs"):
            return _response(request, 200, json=self.public_jwks())
        if path.endswith("/protocol/openid-connect/token"):
            form = parse_qs(request.content.decode())
            code = form.get("code", [""])[0]
            if code not in self.codes or code in self.used_codes:
                return _response(request, 400, json={"error": "invalid_grant"})
            verifier = form.get("code_verifier", [""])[0]
            challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
            if not self.challenge or challenge != self.challenge:
                return _response(request, 
                    400, json={"error": "invalid_grant", "error_description": "PKCE"}
                )
            self.used_codes.add(code)
            signing_key = self.sign_with or self.key
            token = jwt.encode(
                {"alg": "RS256", "kid": signing_key.kid, "typ": "JWT"},
                self.claims(),
                signing_key,
            )
            return _response(request, 
                200,
                json={
                    "access_token": "not-used-by-researchos",
                    "token_type": "Bearer",
                    "expires_in": 300,
                    "id_token": token.decode(),
                },
            )
        return _response(request, 404, json={"error": "not_found"})


@pytest.fixture
def idp(monkeypatch, settings) -> FakeIdP:
    fake = FakeIdP()

    def http_client(**kwargs):
        kwargs.pop("timeout", None)
        return httpx.Client(transport=httpx.MockTransport(fake.handler), **kwargs)

    def oauth_client(**kwargs):
        kwargs.pop("timeout", None)
        transport_module = httpx2 if httpx2 is not None else httpx
        return OAuth2Client(transport=transport_module.MockTransport(fake.handler), **kwargs)

    monkeypatch.setattr(oidc, "http_client", http_client)
    monkeypatch.setattr(oidc, "oauth_client", oauth_client)
    settings.set(
        oidc_enabled=True,
        oidc_issuer=ISSUER,
        oidc_client_id=CLIENT_ID,
        oidc_client_secret=SecretStr(CLIENT_SECRET),
        oidc_redirect_uri=REDIRECT_URI,
        oidc_scopes="openid profile email",
        oidc_http_timeout_seconds=5,
    )
    return fake


def begin(session: TestClient, fake: FakeIdP) -> dict[str, str]:
    response = session.get("/api/v1/auth/oidc/start", follow_redirects=False)
    assert response.status_code == 302, response.text
    query = parse_qs(urlsplit(response.headers["location"]).query)
    fake.nonce = query["nonce"][0]
    fake.challenge = query["code_challenge"][0]
    assert query["code_challenge_method"] == ["S256"]
    assert query["response_type"] == ["code"]
    assert query["client_id"] == [CLIENT_ID]
    return {key: values[0] for key, values in query.items()}


def callback(session: TestClient, code: str, state: str):
    return session.get(
        "/api/v1/auth/oidc/callback",
        params={"code": code, "state": state},
        follow_redirects=False,
    )


def test_disabled_oidc_is_invisible_and_never_touches_the_database(settings):
    settings.set(oidc_enabled=False, oidc_issuer="", oidc_client_id="")

    client = browser()
    config = client.get("/api/v1/auth/oidc/config")
    assert config.status_code == 200
    assert config.json() == {"enabled": False, "login_url": "/api/v1/auth/oidc/start"}
    assert client.get("/api/v1/auth/oidc/start").status_code == 404
    callback_response = client.get(
        "/api/v1/auth/oidc/callback", params={"code": "c", "state": "s"}
    )
    assert callback_response.status_code == 404

    with session_factory()() as db:
        assert db.scalar(select(func.count()).select_from(OidcLoginState)) == 0
        assert db.scalar(select(func.count()).select_from(ExternalIdentity)) == 0


def test_config_reports_enabled_after_configuration(idp):
    assert browser().get("/api/v1/auth/oidc/config").json() == {
        "enabled": True,
        "login_url": "/api/v1/auth/oidc/start",
    }


def test_valid_login_creates_one_user_and_uses_the_password_session_cookie(idp):
    client = browser()
    query = begin(client, idp)
    response = callback(client, idp.issue_code(), query["state"])

    assert response.status_code == 303, response.text
    assert response.headers["location"] == "/"
    assert client.cookies.get("ros_session")

    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "alice@example.com"
    assert me.json()["display_name"] == "Alice Researcher"

    with session_factory()() as db:
        user = db.scalar(select(User).where(User.email == "alice@example.com"))
        identity = db.scalar(select(ExternalIdentity))
        assert identity is not None
        assert identity.user_id == user.id
        assert identity.provider == ISSUER
        assert identity.subject == "keycloak-subject-1"
        assert db.scalar(
            select(func.count()).select_from(Workspace).where(Workspace.created_by == user.id)
        ) == 1


def test_second_login_with_same_subject_links_the_same_user(idp):
    first = browser()
    query = begin(first, idp)
    assert callback(first, idp.issue_code(), query["state"]).status_code == 303

    second = browser()
    query = begin(second, idp)
    assert callback(second, idp.issue_code(), query["state"]).status_code == 303

    with session_factory()() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 1
        assert db.scalar(select(func.count()).select_from(ExternalIdentity)) == 1


def test_existing_password_account_is_linked_by_verified_email(idp):
    local = sign_up()
    email = local.user["email"]
    idp.claims_override = {"email": email, "name": "Linked Person"}

    client = browser()
    query = begin(client, idp)
    assert callback(client, idp.issue_code(), query["state"]).status_code == 303

    with session_factory()() as db:
        user = db.scalar(select(User).where(User.email == email))
        assert str(user.id) == local.user["id"]
        identity = db.scalar(select(ExternalIdentity).where(ExternalIdentity.user_id == user.id))
        assert identity.email == email
        assert db.scalar(select(func.count()).select_from(User)) == 1


@pytest.mark.parametrize(
    ("override", "expected_code"),
    [
        ({"iss": "https://evil.test/realms/researchos"}, "oidc_id_token_invalid"),
        ({"aud": "another-client"}, "oidc_id_token_invalid"),
        ({"nonce": "not-the-nonce"}, "oidc_nonce_invalid"),
    ],
)
def test_bad_issuer_audience_or_nonce_is_rejected(idp, override, expected_code):
    client = browser()
    query = begin(client, idp)
    idp.claims_override = override
    response = callback(client, idp.issue_code(), query["state"])

    assert response.status_code == 401
    assert response.json()["error"]["code"] == expected_code
    with session_factory()() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 0
        assert db.scalar(select(func.count()).select_from(ExternalIdentity)) == 0


def test_invalid_signature_is_rejected(idp):
    client = browser()
    query = begin(client, idp)
    idp.sign_with = idp.untrusted_key
    response = callback(client, idp.issue_code(), query["state"])

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "oidc_id_token_invalid"
    assert client.cookies.get("ros_session") is None


def test_wrong_state_is_rejected(idp):
    client = browser()
    begin(client, idp)
    response = callback(client, idp.issue_code(), "not-the-state")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "oidc_invalid_state"


def test_state_replay_is_rejected_even_with_a_fresh_code(idp):
    client = browser()
    query = begin(client, idp)
    assert callback(client, idp.issue_code(), query["state"]).status_code == 303

    replay = callback(client, idp.issue_code(), query["state"])
    assert replay.status_code == 400
    assert replay.json()["error"]["code"] == "oidc_invalid_state"


def test_code_replay_is_rejected_by_the_token_endpoint(idp):
    client = browser()
    query = begin(client, idp)
    code = idp.issue_code()
    assert callback(client, code, query["state"]).status_code == 303

    second = browser()
    query = begin(second, idp)
    replay = callback(second, code, query["state"])
    assert replay.status_code == 400
    assert replay.json()["error"]["code"] == "oidc_token_exchange_failed"


def test_unverified_email_creates_no_account(idp):
    idp.claims_override = {"email_verified": False}
    client = browser()
    query = begin(client, idp)
    response = callback(client, idp.issue_code(), query["state"])

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "oidc_email_unverified"
    with session_factory()() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 0
        assert db.scalar(select(func.count()).select_from(ExternalIdentity)) == 0


def test_provider_error_does_not_echo_untrusted_input(idp):
    client = browser()
    begin(client, idp)
    response = client.get(
        "/api/v1/auth/oidc/callback",
        params={"error": "access_denied", "error_description": "<script>alert(1)</script>"},
        follow_redirects=False,
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "oidc_provider_error"
    assert "<script>" not in response.text
