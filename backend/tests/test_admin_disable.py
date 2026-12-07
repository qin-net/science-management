"""AUDIT-11 global-admin account disable/enable and session revocation."""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from researchos.db import session_factory
from researchos.main import app
from researchos.models import AuthSession, User
from tests.conftest import Account, sign_up

PASSWORD = "correct horse battery"


def client() -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


def admin(monkeypatch, account: Account) -> None:
    monkeypatch.setenv("RESEARCHOS_ADMIN_EMAILS", account.user["email"].upper())


def disable(account: Account, user_id: str):
    return account.client.post(f"/api/v1/auth/admin/users/{user_id}/disable")


def enable(account: Account, user_id: str):
    return account.client.post(f"/api/v1/auth/admin/users/{user_id}/enable")


def test_global_admin_list_is_the_only_guard(owner, monkeypatch):
    target = sign_up()
    monkeypatch.delenv("RESEARCHOS_ADMIN_EMAILS", raising=False)
    denied = disable(owner, target.user["id"])
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "forbidden"

    monkeypatch.setenv("RESEARCHOS_ADMIN_EMAILS", "someone-else@example.com")
    assert disable(owner, target.user["id"]).status_code == 403
    assert owner.client.get("/api/v1/auth/admin/config").json() == {"enabled": False}

    admin(monkeypatch, owner)
    assert owner.client.get("/api/v1/auth/admin/config").json() == {"enabled": True}
    assert target.client.get("/api/v1/auth/admin/config").json() == {"enabled": False}


def test_disable_is_idempotent_revokes_sessions_and_blocks_login(owner, monkeypatch):
    admin(monkeypatch, owner)
    target = sign_up()
    assert target.client.get("/api/v1/auth/me").status_code == 200

    first = disable(owner, target.user["id"])
    assert first.status_code == 200, first.text
    assert first.json() == {"user_id": target.user["id"], "is_active": False}
    assert target.client.get("/api/v1/auth/me").status_code == 401
    with session_factory()() as db:
        active_sessions = db.scalar(
            select(func.count())
            .select_from(AuthSession)
            .where(
                AuthSession.user_id == uuid.UUID(target.user["id"]),
                AuthSession.revoked_at.is_(None),
            )
        )
        target_row = db.get(User, uuid.UUID(target.user["id"]))
        assert active_sessions == 0
        assert target_row.is_active is False

    second = disable(owner, target.user["id"])
    assert second.status_code == 200
    assert second.json()["is_active"] is False

    blocked = client().post(
        "/api/v1/auth/login", json={"email": target.user["email"], "password": PASSWORD}
    )
    assert blocked.status_code == 401
    assert blocked.json()["error"]["code"] == "invalid_credentials"


def test_enable_is_idempotent_and_restores_login(owner, monkeypatch):
    admin(monkeypatch, owner)
    target = sign_up()
    assert disable(owner, target.user["id"]).json()["is_active"] is False

    first = enable(owner, target.user["id"])
    assert first.status_code == 200, first.text
    assert first.json() == {"user_id": target.user["id"], "is_active": True}
    assert enable(owner, target.user["id"]).json()["is_active"] is True

    login = client().post(
        "/api/v1/auth/login", json={"email": target.user["email"], "password": PASSWORD}
    )
    assert login.status_code == 200
    assert login.cookies["ros_session"]


def test_unknown_user_is_not_found_for_an_admin(owner, monkeypatch):
    admin(monkeypatch, owner)
    missing = str(uuid.uuid4())
    assert disable(owner, missing).status_code == 404
    assert enable(owner, missing).status_code == 404


def test_enable_is_admin_only_too(owner, monkeypatch):
    target = sign_up()
    monkeypatch.setenv("RESEARCHOS_ADMIN_EMAILS", "someone-else@example.com")
    assert enable(owner, target.user["id"]).status_code == 403
    monkeypatch.delenv("RESEARCHOS_ADMIN_EMAILS", raising=False)
    assert disable(owner, target.user["id"]).status_code == 403
    assert owner.client.get("/api/v1/auth/admin/config").json() == {"enabled": False}


def test_disabled_flag_blocks_a_session_even_without_a_successful_revoke(owner, monkeypatch):
    admin(monkeypatch, owner)
    target = sign_up()
    assert disable(owner, target.user["id"]).status_code == 200
    # Simulate a missed revocation during a crash/race: the session row is live again, but the
    # account flag alone must still reject it.
    with session_factory()() as db:
        db.execute(
            update(AuthSession)
            .where(AuthSession.user_id == uuid.UUID(target.user["id"]))
            .values(revoked_at=None)
        )
        db.commit()
    assert target.client.get("/api/v1/auth/me").status_code == 401


def test_admin_endpoints_require_an_authenticated_user():
    anonymous = client()
    assert anonymous.get("/api/v1/auth/admin/config").status_code == 401
    missing = str(uuid.uuid4())
    assert anonymous.post(f"/api/v1/auth/admin/users/{missing}/disable").status_code == 401
    assert anonymous.post(f"/api/v1/auth/admin/users/{missing}/enable").status_code == 401
