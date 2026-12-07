"""AUDIT-11 password recovery with stateless HMAC tokens."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from researchos import password_reset
from researchos.db import session_factory
from researchos.main import app
from researchos.models import User
from tests.conftest import Account, sign_up

OLD_PASSWORD = "correct horse battery"
NEW_PASSWORD = "a different long password"


def client() -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


def capture(monkeypatch) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []

    def fake(email: str, token: str) -> bool:
        sent.append((email, token))
        return True

    monkeypatch.setattr(password_reset, "send_password_reset_email", fake)
    return sent


def configure(monkeypatch) -> None:
    monkeypatch.setenv("PASSWORD_RESET_SECRET", "test-only-reset-secret")


def request_reset(account: Account) -> None:
    response = client().post(
        "/api/v1/auth/password-reset/request", json={"email": account.user["email"]}
    )
    assert response.status_code == 202, response.text


def user_id(account: Account) -> uuid.UUID:
    return uuid.UUID(account.user["id"])


def test_reset_token_ttl_is_thirty_minutes():
    assert password_reset.RESET_TTL_SECONDS == 30 * 60


def test_reset_is_unavailable_without_a_secret(monkeypatch):
    monkeypatch.delenv("PASSWORD_RESET_SECRET", raising=False)
    request = client().post("/api/v1/auth/password-reset/request", json={"email": "a@example.com"})
    assert request.status_code == 503
    assert request.json()["error"]["code"] == "password_reset_unavailable"
    confirm = client().post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": "anything", "new_password": NEW_PASSWORD},
    )
    assert confirm.status_code == 503


def test_request_is_generic_and_never_returns_the_token(owner, monkeypatch):
    configure(monkeypatch)
    sent = capture(monkeypatch)
    request_reset(owner)
    assert len(sent) == 1
    assert sent[0][0] == owner.user["email"]

    unknown = client().post(
        "/api/v1/auth/password-reset/request", json={"email": "nobody@example.com"}
    )
    disabled = sign_up()
    with session_factory()() as db:
        db.execute(update(User).where(User.id == user_id(disabled)).values(is_active=False))
        db.commit()
    disabled_response = client().post(
        "/api/v1/auth/password-reset/request", json={"email": disabled.user["email"]}
    )
    assert unknown.status_code == disabled_response.status_code == 202
    assert unknown.json() == disabled_response.json() == {"status": "accepted"}
    assert "token" not in unknown.text.lower()
    assert len(sent) == 1


def test_confirm_resets_password_revokes_sessions_and_rejects_replay(owner, monkeypatch):
    configure(monkeypatch)
    sent = capture(monkeypatch)
    request_reset(owner)
    token = sent[0][1]
    # The browser still has the registration session; confirmation must revoke it.
    assert owner.client.get("/api/v1/auth/me").status_code == 200

    confirmed = client().post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": NEW_PASSWORD},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json() == {"status": "password_reset"}
    assert "ros_session" not in confirmed.cookies
    assert owner.client.get("/api/v1/auth/me").status_code == 401

    old = client().post(
        "/api/v1/auth/login", json={"email": owner.user["email"], "password": OLD_PASSWORD}
    )
    assert old.status_code == 401
    new = client().post(
        "/api/v1/auth/login", json={"email": owner.user["email"], "password": NEW_PASSWORD}
    )
    assert new.status_code == 200

    replay = client().post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": "yet another long password"},
    )
    assert replay.status_code == 400
    assert replay.json()["error"]["code"] == "invalid_reset_token"


def test_tampered_expired_and_stale_tokens_are_rejected(owner, monkeypatch):
    configure(monkeypatch)
    sent = capture(monkeypatch)
    request_reset(owner)
    token = sent[0][1]

    tampered = token[:-2] + ("AA" if token[-2:] != "AA" else "BB")
    response = client().post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": tampered, "new_password": NEW_PASSWORD},
    )
    assert response.status_code == 400

    # Move the module clock past the 30-minute window.
    future = datetime.now(UTC) + timedelta(seconds=password_reset.RESET_TTL_SECONDS + 5)
    monkeypatch.setattr(password_reset.time, "time", lambda: future.timestamp())
    expired = client().post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": NEW_PASSWORD},
    )
    assert expired.status_code == 400


def test_password_change_invalidates_outstanding_token(owner, monkeypatch):
    configure(monkeypatch)
    sent = capture(monkeypatch)
    request_reset(owner)
    token = sent[0][1]
    with session_factory()() as db:
        user = db.get(User, user_id(owner))
        user.password_hash = "$argon2id$changed-after-token"
        db.commit()
    response = client().post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": NEW_PASSWORD},
    )
    assert response.status_code == 400


def test_disabled_user_cannot_use_a_reset_token(owner, monkeypatch):
    configure(monkeypatch)
    sent = capture(monkeypatch)
    request_reset(owner)
    token = sent[0][1]
    with session_factory()() as db:
        db.execute(update(User).where(User.id == user_id(owner)).values(is_active=False))
        db.commit()
    response = client().post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": NEW_PASSWORD},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "account_inactive"


def test_short_password_is_a_validation_error(owner, monkeypatch):
    configure(monkeypatch)
    sent = capture(monkeypatch)
    request_reset(owner)
    response = client().post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": sent[0][1], "new_password": "short"},
    )
    assert response.status_code == 422


def test_request_response_is_identical_for_active_disabled_and_unknown_accounts(owner, monkeypatch):
    configure(monkeypatch)
    sent = capture(monkeypatch)
    disabled = sign_up()
    with session_factory()() as db:
        db.execute(update(User).where(User.id == user_id(disabled)).values(is_active=False))
        db.commit()
    unknown = f"missing-{uuid.uuid4().hex}@example.com"
    responses = [
        client().post("/api/v1/auth/password-reset/request", json={"email": email})
        for email in (owner.user["email"], disabled.user["email"], unknown)
    ]
    assert {response.status_code for response in responses} == {202}
    assert {tuple(response.json().items()) for response in responses} == {(("status", "accepted"),)}
    # Only the active account is mailed; the others are indistinguishable on the wire.
    assert len(sent) == 1 and sent[0][0] == owner.user["email"]


def test_request_rate_limit_keeps_the_same_response_and_sends_one_email(owner, monkeypatch):
    configure(monkeypatch)
    sent = capture(monkeypatch)
    monkeypatch.setattr(password_reset, "RESET_REQUESTS_PER_WINDOW", 1)
    first = client().post(
        "/api/v1/auth/password-reset/request", json={"email": owner.user["email"]}
    )
    second = client().post(
        "/api/v1/auth/password-reset/request", json={"email": owner.user["email"]}
    )
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json() == {"status": "accepted"}
    assert len(sent) == 1


def test_confirm_revokes_every_session_of_the_user(owner, monkeypatch):
    configure(monkeypatch)
    sent = capture(monkeypatch)
    request_reset(owner)
    second = client()
    login = second.post(
        "/api/v1/auth/login", json={"email": owner.user["email"], "password": OLD_PASSWORD}
    )
    assert login.status_code == 200, login.text
    assert second.get("/api/v1/auth/me").status_code == 200

    confirmed = client().post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": sent[0][1], "new_password": NEW_PASSWORD},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert owner.client.get("/api/v1/auth/me").status_code == 401
    assert second.get("/api/v1/auth/me").status_code == 401


@pytest.mark.parametrize("token", ["no-separator", "a.b", "a.b.c", "x" * 4097])
def test_malformed_tokens_are_rejected(owner, monkeypatch, token):
    configure(monkeypatch)
    response = client().post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": NEW_PASSWORD},
    )
    # 422 for bodies that exceed the schema bound, 400 for malformed HMAC token shapes.
    assert response.status_code in {400, 422}
    if response.status_code == 400:
        assert response.json()["error"]["code"] == "invalid_reset_token"
