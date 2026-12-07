"""Registration, login and session lifecycle."""

import os
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from researchos import events, oidc, password_reset, team_roles
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError
from researchos.models import (
    AuthSession,
    ExternalIdentity,
    OidcLoginState,
    User,
    Workspace,
    WorkspaceMember,
)
from researchos.schemas import LoginRequest, OidcConfigOut, RegisterRequest, UserOut
from researchos.security import (
    COOKIE_NAME,
    create_session,
    current_user,
    hash_password,
    revoke_session,
    token_hash,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])

# Verified against when the account does not exist, so both failures cost the same.
_DECOY_HASH = hash_password("researchos-decoy-password")


def _set_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


OIDC_LOGIN_URL = "/api/v1/auth/oidc/start"


def _oidc_configured(settings: Settings) -> bool:
    issuer = settings.oidc_issuer.strip().rstrip("/")
    redirect_uri = settings.oidc_redirect_uri.strip()
    return bool(
        settings.oidc_enabled
        and 0 < len(issuer) <= 255
        and settings.oidc_client_id.strip()
        and 0 < len(redirect_uri) <= 500
        and "openid" in {scope.strip() for scope in settings.oidc_scopes.split()}
    )


def _require_oidc() -> Settings:
    """Reject disabled or half-configured SSO *before* any database work."""
    settings = get_settings()
    if not settings.oidc_enabled:
        # Same 404 as an unknown route: a disabled feature should not advertise itself.
        raise ApiError(404, "oidc_disabled", "single sign-on is not enabled")
    if not _oidc_configured(settings):
        raise ApiError(
            503,
            "oidc_misconfigured",
            "OIDC is enabled but OIDC_ISSUER, OIDC_CLIENT_ID, OIDC_REDIRECT_URI "
            "or the openid scope is missing",
        )
    return settings


def _verified_email(claims: dict) -> str:
    email = claims.get("email")
    verified = claims.get("email_verified")
    # Linking by email is only safe when the provider says the address is verified.
    if not isinstance(email, str) or not email.strip():
        raise ApiError(
            403, "oidc_email_unverified", "the identity provider supplied no email address"
        )
    if verified is not True and str(verified).lower() != "true":
        raise ApiError(
            403,
            "oidc_email_unverified",
            "the identity provider has not verified this email address",
        )
    normalized = email.strip().lower()
    if len(normalized) > 320:
        raise ApiError(403, "oidc_email_unverified", "the email address is too long")
    return normalized


def _update_identity_email(identity: ExternalIdentity, claims: dict) -> None:
    email = claims.get("email")
    if isinstance(email, str) and str(claims.get("email_verified")).lower() == "true":
        normalized = email.strip().lower()
        if 0 < len(normalized) <= 320:
            # Keep the latest verified address for audit without rewriting the login email.
            identity.email = normalized


def _display_name(claims: dict, email: str) -> str:
    for key in ("name", "preferred_username"):
        value = claims.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:200]
    return (email.split("@", 1)[0] or "Researcher")[:200]


def _new_oidc_user(db: Session, email: str, display_name: str) -> User:
    """Create a local account with no usable password plus its personal workspace.

    This mirrors ``register``: an SSO user owns one workspace and sees nothing else unless
    an owner explicitly invites them. A random password hash means the account cannot be
    entered through the password form, but it can be linked later.
    """
    user = User(
        email=email,
        display_name=display_name,
        password_hash=hash_password(secrets.token_urlsafe(32)),
    )
    db.add(user)
    db.flush()
    workspace = Workspace(name=f"{display_name} 的工作区"[:200], created_by=user.id)
    db.add(workspace)
    db.flush()
    db.add(
        WorkspaceMember(
            workspace_id=workspace.id,
            user_id=user.id,
            role="owner",
            research_role="owner",
            capabilities=list(team_roles.CAPABILITIES),
        )
    )
    events.record(
        db,
        event_type="workspace.created",
        object_type="workspace",
        object_id=workspace.id,
        workspace_id=workspace.id,
        project_id=None,
        actor_id=user.id,
    )
    return user


def _link_or_create_user(db: Session, provider: str, claims: dict) -> User:
    """Resolve ``provider+subject`` first, then link by verified email or create."""
    subject = claims["sub"]
    identity = db.scalar(
        select(ExternalIdentity).where(
            ExternalIdentity.provider == provider,
            ExternalIdentity.subject == subject,
        )
    )
    if identity is not None:
        user = db.get(User, identity.user_id)
        if user is None or not user.is_active:
            raise ApiError(403, "account_inactive", "this account is not active")
        _update_identity_email(identity, claims)
        return user

    email = _verified_email(claims)
    user = db.scalar(select(User).where(User.email == email))
    if user is not None and not user.is_active:
        raise ApiError(403, "account_inactive", "this account is not active")
    try:
        if user is None:
            user = _new_oidc_user(db, email, _display_name(claims, email))
        db.add(
            ExternalIdentity(
                user_id=user.id,
                provider=provider,
                subject=subject,
                email=email,
            )
        )
        db.flush()
    except IntegrityError as exc:
        # Two callbacks for the same subject can race. The winner already linked; use it.
        db.rollback()
        identity = db.scalar(
            select(ExternalIdentity).where(
                ExternalIdentity.provider == provider,
                ExternalIdentity.subject == subject,
            )
        )
        if identity is None:
            raise ApiError(
                409, "identity_conflict", "the external identity could not be linked"
            ) from exc
        user = db.get(User, identity.user_id)
        if user is None or not user.is_active:
            raise ApiError(403, "account_inactive", "this account is not active") from exc
    return user


@router.get("/oidc/config", response_model=OidcConfigOut)
def oidc_config() -> OidcConfigOut:
    """Capability probe for the login page; reads settings and never the database."""
    return OidcConfigOut(
        enabled=_oidc_configured(get_settings()),
        login_url=OIDC_LOGIN_URL,
    )


@router.get("/oidc/start")
def oidc_start(db: Session = Depends(get_db)) -> RedirectResponse:
    """Begin authorization-code + PKCE by sending the browser to the provider."""
    settings = _require_oidc()
    metadata = oidc.discover(settings.oidc_issuer)
    state = oidc.new_state()
    nonce = oidc.new_nonce()
    verifier = oidc.new_code_verifier()
    now = datetime.now(UTC)
    # Bound the table: a state row is useful for at most the configured TTL.
    db.execute(delete(OidcLoginState).where(OidcLoginState.expires_at < now - timedelta(hours=1)))
    db.add(
        OidcLoginState(
            state_hash=token_hash(state),
            nonce=nonce,
            code_verifier=verifier,
            redirect_uri=settings.oidc_redirect_uri,
            expires_at=now + timedelta(seconds=settings.oidc_state_ttl_seconds),
        )
    )
    db.commit()
    return RedirectResponse(
        oidc.authorization_url(
            metadata,
            client_id=settings.oidc_client_id,
            redirect_uri=settings.oidc_redirect_uri,
            scopes=settings.oidc_scopes,
            state=state,
            nonce=nonce,
            challenge=oidc.code_challenge(verifier),
        ),
        status_code=302,
    )


@router.get("/oidc/callback")
def oidc_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Redeem a one-time code and issue the same session cookie as password login."""
    settings = _require_oidc()
    if error:
        # The provider's description is not echoed: it is untrusted query input.
        raise ApiError(400, "oidc_provider_error", "the identity provider rejected the sign-in")
    if not state or len(state) > 512 or not code or len(code) > 8192:
        raise ApiError(400, "oidc_invalid_request", "the sign-in response is incomplete")

    now = datetime.now(UTC)
    # Single atomic statement: concurrent replays cannot both observe an unconsumed state.
    row = db.execute(
        update(OidcLoginState)
        .where(
            OidcLoginState.state_hash == token_hash(state),
            OidcLoginState.consumed_at.is_(None),
            OidcLoginState.expires_at > now,
        )
        .values(consumed_at=now)
        .returning(
            OidcLoginState.nonce,
            OidcLoginState.code_verifier,
            OidcLoginState.redirect_uri,
        )
    ).first()
    db.commit()
    if row is None:
        raise ApiError(
            400, "oidc_invalid_state", "the sign-in state is unknown, expired or already used"
        )
    nonce, verifier, redirect_uri = row

    metadata = oidc.discover(settings.oidc_issuer)
    tokens = oidc.exchange_code(
        metadata,
        code=code,
        redirect_uri=redirect_uri,
        verifier=verifier,
        client_id=settings.oidc_client_id,
        client_secret=settings.oidc_client_secret.get_secret_value(),
    )
    claims = oidc.validate_id_token(
        tokens["id_token"],
        metadata=metadata,
        issuer=settings.oidc_issuer,
        client_id=settings.oidc_client_id,
        nonce=nonce,
    )
    user = _link_or_create_user(db, settings.oidc_issuer.strip().rstrip("/"), claims)
    session_token = create_session(db, user)
    db.commit()

    target = settings.oidc_post_login_redirect or "/"
    if not target.startswith("/") or target.startswith("//"):
        target = "/"
    response = RedirectResponse(target, status_code=303)
    _set_cookie(response, session_token)
    return response


@router.post("/register", status_code=201, response_model=UserOut)
def register(payload: RegisterRequest, response: Response, db: Session = Depends(get_db)) -> User:
    if not get_settings().allow_registration:
        raise ApiError(403, "registration_closed", "registration is disabled on this server")
    user = User(
        email=payload.email.lower(),
        display_name=payload.display_name.strip(),
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ApiError(409, "email_taken", "an account with this email already exists") from exc
    name = payload.workspace_name or f"{user.display_name} 的工作区"
    workspace = Workspace(name=name, created_by=user.id)
    db.add(workspace)
    db.flush()
    db.add(
        WorkspaceMember(
            workspace_id=workspace.id,
            user_id=user.id,
            role="owner",
            research_role="owner",
            capabilities=list(team_roles.CAPABILITIES),
        )
    )
    events.record(
        db,
        event_type="workspace.created",
        object_type="workspace",
        object_id=workspace.id,
        workspace_id=workspace.id,
        project_id=None,
        actor_id=user.id,
    )
    token = create_session(db, user)
    db.commit()
    _set_cookie(response, token)
    return user


@router.post("/login", response_model=UserOut)
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)) -> User:
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    stored = user.password_hash if user else _DECOY_HASH
    if not verify_password(stored, payload.password) or user is None or not user.is_active:
        raise ApiError(401, "invalid_credentials", "email or password is incorrect")
    token = create_session(db, user)
    db.commit()
    _set_cookie(response, token)
    return user


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    _: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    revoke_session(db, request.cookies[COOKIE_NAME])
    db.commit()
    response.delete_cookie(COOKIE_NAME, path="/")


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)) -> User:
    return user


# ---------------------------------------------------------------------------------------------
# AUDIT-11: password recovery and global administrator controls
# ---------------------------------------------------------------------------------------------


class PasswordResetRequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr


class PasswordResetConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=4096)
    new_password: str = Field(min_length=10, max_length=200)


def _require_password_reset() -> None:
    if not password_reset.reset_available():
        raise ApiError(
            503,
            "password_reset_unavailable",
            "password reset is not configured on this server",
        )


@router.post("/password-reset/request", status_code=202)
def password_reset_request(
    payload: PasswordResetRequestIn,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    """Always the same 202: unknown, inactive and known accounts are indistinguishable."""
    _require_password_reset()
    # Count every address, including unknown and inactive ones, before the account lookup. The
    # rate limiter therefore behaves identically for both and cannot become an enumeration
    # signal. When the window is exceeded we still return the generic 202 but send nothing.
    allowed = password_reset.allow_request(payload.email)
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if allowed and user is not None and user.is_active:
        try:
            token, _expires_at = password_reset.issue_token(user)
        except password_reset.ResetTokenError:
            # The secret was removed between the availability check and issue; stay generic.
            return {"status": "accepted"}
        # Send after the response is committed. SMTP latency then cannot distinguish an active
        # account from an unknown one on the wire, which would otherwise be a timing oracle.
        background.add_task(password_reset.send_password_reset_email, user.email, token)
    return {"status": "accepted"}


@router.post("/password-reset/confirm")
def password_reset_confirm(
    payload: PasswordResetConfirmIn,
    db: Session = Depends(get_db),
) -> dict:
    _require_password_reset()
    try:
        claims = password_reset.consume_token(payload.token)
        user_id = uuid.UUID(claims["uid"])
    except (password_reset.ResetTokenError, ValueError, KeyError, TypeError):
        raise ApiError(
            400, "invalid_reset_token", "the password reset token is invalid or has expired"
        ) from None
    user = db.get(User, user_id)
    if user is None:
        raise ApiError(
            400, "invalid_reset_token", "the password reset token is invalid or has expired"
        )
    if not user.is_active:
        raise ApiError(403, "account_inactive", "this account is not active")
    if not user.password_hash.startswith(claims["pp"]):
        # The password changed after the token was issued; the old link cannot reset it.
        raise ApiError(
            400, "invalid_reset_token", "the password reset token is invalid or has expired"
        )
    now = datetime.now(UTC)
    user.password_hash = hash_password(payload.new_password)
    db.execute(
        update(AuthSession)
        .where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    db.commit()
    return {"status": "password_reset"}


def _admin_emails() -> set[str]:
    raw = os.environ.get("RESEARCHOS_ADMIN_EMAILS", "")
    return {value.strip().lower() for value in raw.split(",") if value.strip()}


def _require_global_admin(user: User) -> None:
    if user.email.lower() not in _admin_emails():
        # There is no workspace role that grants this: it is an operator-configured list.
        raise ApiError(403, "forbidden", "a global administrator is required")


@router.get("/admin/config")
def admin_config(user: User = Depends(current_user)) -> dict:
    return {"enabled": user.email.lower() in _admin_emails()}


@router.post("/admin/users/{user_id}/disable")
def admin_disable_user(
    user_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    _require_global_admin(user)
    target = db.get(User, user_id)
    if target is None:
        raise ApiError(404, "not_found", "user not found")
    target.is_active = False
    db.execute(
        update(AuthSession)
        .where(AuthSession.user_id == target.id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    db.commit()
    return {"user_id": str(target.id), "is_active": target.is_active}


@router.post("/admin/users/{user_id}/enable")
def admin_enable_user(
    user_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    _require_global_admin(user)
    target = db.get(User, user_id)
    if target is None:
        raise ApiError(404, "not_found", "user not found")
    target.is_active = True
    db.commit()
    return {"user_id": str(target.id), "is_active": target.is_active}
