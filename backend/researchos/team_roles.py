"""Research roles, capability sets and external-collaborator expiry (TEAM-02).

The legacy workspace role stays the source of truth for owner/admin membership
administration. Research roles and explicit capabilities are the source of truth for
object access. Backfilled defaults reproduce the old role semantics exactly:

    legacy owner/admin -> owner/admin research role, all capabilities
    legacy member      -> student research role, view/edit/run
    legacy viewer      -> student research role, view only
"""

from datetime import UTC, datetime

RESEARCH_ROLES = ("student", "advisor", "admin", "owner", "external")
CAPABILITIES = ("view", "edit", "run", "share", "manage")

# Old role -> research role. Kept stable so pre-0049 rows keep their meaning.
LEGACY_TO_RESEARCH = {
    "owner": "owner",
    "admin": "admin",
    "member": "student",
    "viewer": "student",
}

# Old role -> capabilities. This is the backward-compatible default matrix.
LEGACY_CAPABILITIES = {
    "owner": list(CAPABILITIES),
    "admin": list(CAPABILITIES),
    "member": ["view", "edit", "run"],
    "viewer": ["view"],
}

# Research-role defaults used when a caller assigns a research role without capabilities.
DEFAULT_CAPABILITIES = {
    "owner": list(CAPABILITIES),
    "admin": list(CAPABILITIES),
    "advisor": list(CAPABILITIES),
    "student": ["view", "edit", "run"],
    "external": ["view"],
}

# Which capabilities may be granted with each research role. External collaborators may be
# given research capabilities, but never workspace administration or sharing rights.
GRANTABLE_CAPABILITIES = {
    "owner": set(CAPABILITIES),
    "admin": set(CAPABILITIES),
    "advisor": set(CAPABILITIES),
    "student": {"view", "edit", "run"},
    "external": {"view", "edit", "run"},
}

# Legacy role values allowed for a research role. The legacy role still controls the
# owner/admin guards in the members API.
ALLOWED_LEGACY_ROLES = {
    "owner": {"owner"},
    "admin": {"admin"},
    "advisor": {"member"},
    "student": {"member", "viewer"},
    "external": {"viewer", "member"},
}

MINIMUM_CAPABILITY = {
    "viewer": "view",
    "member": "edit",
    "run": "run",
    "admin": "manage",
}


def ordered(values) -> list[str]:
    """Return a deterministic capability list: known capabilities in canonical order."""
    present = set(values or ())
    return [name for name in CAPABILITIES if name in present]


def normalize_capabilities(values, research_role: str) -> list[str]:
    """Validate and canonicalise an explicit capability list.

    Returns the role default when values is None. Raises ValueError for an empty list,
    an unknown name, a duplicate, a missing ``view`` or a capability the role may not grant.
    """
    if values is None:
        return list(DEFAULT_CAPABILITIES[research_role])
    names = list(values)
    if not names:
        raise ValueError("capabilities must not be empty")
    if len(set(names)) != len(names):
        raise ValueError("capabilities must not contain duplicates")
    unknown = sorted(set(names) - set(CAPABILITIES))
    if unknown:
        raise ValueError(f"unknown capabilities: {', '.join(unknown)}")
    if "view" not in names:
        raise ValueError("capabilities must include view")
    forbidden = sorted(set(names) - GRANTABLE_CAPABILITIES[research_role])
    if forbidden:
        raise ValueError(
            f"{research_role} cannot be granted: {', '.join(forbidden)}"
        )
    if research_role == "owner":
        # An owner must always keep the means to administer the workspace.
        return list(CAPABILITIES)
    return ordered(names)


def derive_legacy_role(research_role: str, capabilities) -> str:
    """Pick the legacy role that carries the same legacy rank as the new assignment."""
    if research_role == "owner":
        return "owner"
    if research_role == "admin":
        return "admin"
    if research_role == "advisor":
        return "member"
    return "member" if set(capabilities) & {"edit", "run", "share", "manage"} else "viewer"


def is_expired(member, now: datetime | None = None) -> bool:
    """Expiry is exclusive: the membership is valid strictly before ``expires_at``.

    At exactly ``expires_at`` the collaborator is already denied. Naive datetimes are
    treated as UTC so a legacy row cannot accidentally become a permanent grant.
    """
    if member.expires_at is None:
        return False
    expires_at = member.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return expires_at <= (now or datetime.now(UTC))


def external_requires_expiry(research_role: str, expires_at: datetime | None) -> bool:
    return research_role == "external" and expires_at is None
