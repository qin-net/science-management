"""Browser Worker: bounded Playwright reads, SSRF policy, credentials and staging.

Spec: specs/browser-worker.md (AUDIT-01, ``browser.read``).

The module keeps the three boundaries the development document asks for:

* one isolated browser context per call, owned by a backend implementation;
* credentials belong to a user and a project, are never echoed or logged, and live in a
  local-only store (no encryption marker);
* network targets are validated before a request and again for the final URL; private,
  loopback, link-local and cloud-metadata hosts are refused.

A fetched page is a *source*, never evidence. A failed fetch records that no content was
obtained; it says nothing about whether relevant research exists. Downloads are staged
only: a later explicit import sends them through the existing PDF pipeline.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import os
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos import storage
from researchos.config import get_settings
from researchos.errors import ApiError
from researchos.models import BrowserArtifact, BrowserFetch, Project, User
from researchos.tools import ToolSpec, register_tool

log = logging.getLogger("researchos.browser")

MAX_URL_CHARS = 2048
MAX_TEXT_CHARS = 20_000
MAX_TITLE_CHARS = 500
MAX_REDIRECTS = 5
DEFAULT_TIMEOUT_SECONDS = 15.0
MAX_TIMEOUT_SECONDS = 30.0
MAX_SCREENSHOT_BYTES = 2 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 10 * 1024 * 1024
MAX_DOWNLOADS = 5
ALLOWED_SCHEMES = {"http", "https"}
BLOCKED_HOSTNAMES = {
    "localhost",
    "metadata",
    "metadata.google.internal",
    "metadata.goog",
    "instance-data",
    "instance-data.ec2.internal",
}
# Suffixes that only resolve inside a network. Refusing them keeps DNS rebinding from
# turning a public-looking name into an intranet address.
BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")


class BrowserError(Exception):
    """A backend failure with an HTTP mapping. It never carries page content."""

    status = 502
    code = "browser_failed"

    def __init__(self, message: str = "browser read failed") -> None:
        super().__init__(message)
        self.message = message


class BrowserTimeout(BrowserError):
    status = 504
    code = "browser_timeout"


class BrowserBlocked(BrowserError):
    status = 403
    code = "browser_blocked"


class BrowserParseError(BrowserError):
    status = 422
    code = "browser_parse_error"


class BrowserUnavailable(BrowserError):
    status = 503
    code = "browser_unavailable"


@dataclass(frozen=True)
class BrowserCredentials:
    """Cookies and storage state for one user in one project. Never serialized to clients."""

    cookies: tuple[dict, ...] = ()
    storage_state: dict | None = None


@dataclass(frozen=True)
class FetchedDownload:
    filename: str
    content: bytes
    media_type: str = "application/octet-stream"


@dataclass(frozen=True)
class FetchedPage:
    final_url: str
    title: str = ""
    text: str = ""
    screenshot: bytes | None = None
    downloads: tuple[FetchedDownload, ...] = field(default_factory=tuple)


class BrowserBackend(Protocol):
    async def read(
        self,
        url: str,
        *,
        timeout: float,
        max_redirects: int,
        credentials: BrowserCredentials | None,
    ) -> FetchedPage: ...


# --------------------------------------------------------------------------------------
# Policy


def _normalize_hostname(raw: str) -> str:
    host = raw.strip().lower().rstrip(".")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not host:
        raise ApiError(400, "browser_url_invalid", "the URL has no host")
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    try:
        return host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ApiError(400, "browser_url_invalid", "the URL host is not valid") from exc


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    # is_global covers loopback, link-local, private, reserved and unspecified ranges.
    return ip.is_global and not ip.is_multicast


def _check_host(host: str, allowed_domains: tuple[str, ...]) -> None:
    if host in BLOCKED_HOSTNAMES or any(host.endswith(suffix) for suffix in BLOCKED_SUFFIXES):
        raise ApiError(403, "browser_host_blocked", "this host is not reachable from the server")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and not _is_public_ip(ip):
        raise ApiError(403, "browser_host_blocked", "this host is not reachable from the server")
    if ip is None:
        # Browsers accept integer, octal and hexadecimal spellings of an IPv4 address
        # (2130706433, 0177.0.0.1, 0x7f000001); none of those are ordinary hostnames.
        numeric = host.isdigit() or host.startswith("0x") or (
            "." in host
            and all(part.isdigit() or part.startswith("0x") for part in host.split("."))
        )
        if numeric:
            raise ApiError(
                403, "browser_host_blocked", "this host is not reachable from the server"
            )
    if allowed_domains and not any(
        host == domain or host.endswith(f".{domain}") for domain in allowed_domains
    ):
        raise ApiError(
            403, "browser_domain_not_allowed", "this domain is outside the allowed list"
        )


def allowed_domains() -> tuple[str, ...]:
    raw = get_settings().browser_allowed_domains
    return tuple(
        item.strip().lower().lstrip("*.").rstrip(".")
        for item in raw.split(",")
        if item.strip()
    )


def validate_target(raw: str, *, domains: tuple[str, ...] | None = None) -> str:
    """Return a normalized URL or raise a structured 400/403 before any network use."""
    if not isinstance(raw, str):
        raise ApiError(400, "browser_url_invalid", "the URL must be a string")
    value = raw.strip()
    if not value:
        raise ApiError(400, "browser_url_invalid", "the URL is empty")
    if len(value) > MAX_URL_CHARS:
        raise ApiError(400, "browser_url_invalid", "the URL is too long")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in value):
        raise ApiError(400, "browser_url_invalid", "the URL contains control characters")
    if "\\" in value:
        raise ApiError(400, "browser_url_invalid", "the URL contains a backslash")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise ApiError(400, "browser_url_invalid", "the URL is malformed") from exc
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise ApiError(400, "browser_scheme_blocked", "only http and https URLs are allowed")
    if parts.username is not None or parts.password is not None:
        raise ApiError(400, "browser_url_invalid", "credentials in the URL are not allowed")
    if not parts.hostname:
        raise ApiError(400, "browser_url_invalid", "the URL has no host")
    host = _normalize_hostname(parts.hostname)
    _check_host(host, domains if domains is not None else allowed_domains())
    if ":" in host:
        netloc = f"[{host}]" + (f":{port}" if port else "")
    else:
        netloc = host + (f":{port}" if port else "")
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, parts.query, ""))


# --------------------------------------------------------------------------------------
# Per-user credentials (local-only abstraction)

class CredentialStore(Protocol):
    local_only: bool
    encrypted_at_rest: bool

    def load(self, user_id: uuid.UUID, project_id: uuid.UUID) -> BrowserCredentials | None: ...

    def save(
        self,
        user_id: uuid.UUID,
        project_id: uuid.UUID,
        credentials: BrowserCredentials,
    ) -> None: ...

    def delete(self, user_id: uuid.UUID, project_id: uuid.UUID) -> None: ...


class LocalCredentialStore:
    """One JSON file per (user, project), mode 0600, outside the database.

    This is intentionally a local-only abstraction: it is *not* encrypted at rest and must
    live on a volume whose access is restricted to the service account. Secrets are never
    returned by an API, written to logs, or stored in ``browser_fetches``.
    """

    local_only = True
    encrypted_at_rest = False

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, user_id: uuid.UUID, project_id: uuid.UUID) -> Path:
        return self.root / str(user_id) / f"{project_id}.json"

    def load(self, user_id: uuid.UUID, project_id: uuid.UUID) -> BrowserCredentials | None:
        path = self._path(user_id, project_id)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            # A corrupt store is treated as empty; it is never echoed.
            log.warning("browser credentials unreadable for one user/project")
            return None
        if not isinstance(payload, dict):
            return None
        raw_cookies = payload.get("cookies")
        cookies: list[dict] = []
        if isinstance(raw_cookies, list):
            cookies = [item for item in raw_cookies if isinstance(item, dict)]
        state = payload.get("storage_state")
        return BrowserCredentials(
            cookies=tuple(cookies),
            storage_state=state if isinstance(state, dict) else None,
        )

    def save(
        self,
        user_id: uuid.UUID,
        project_id: uuid.UUID,
        credentials: BrowserCredentials,
    ) -> None:
        path = self._path(user_id, project_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        write = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        payload = {
            "cookies": list(credentials.cookies),
            "storage_state": credentials.storage_state,
        }
        try:
            write.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.chmod(write, 0o600)
            os.replace(write, path)
        finally:
            write.unlink(missing_ok=True)

    def delete(self, user_id: uuid.UUID, project_id: uuid.UUID) -> None:
        self._path(user_id, project_id).unlink(missing_ok=True)


def credential_store() -> LocalCredentialStore:
    return LocalCredentialStore(Path(get_settings().storage_dir) / "browser-credentials")


def save_credentials(
    user_id: uuid.UUID,
    project_id: uuid.UUID,
    *,
    cookies: list[dict] | None = None,
    storage_state: dict | None = None,
    store: CredentialStore | None = None,
) -> None:
    """Internal enrollment hook; the API in this slice does not expose credential writes."""
    (store or credential_store()).save(
        user_id, project_id, BrowserCredentials(tuple(cookies or ()), storage_state)
    )


# --------------------------------------------------------------------------------------
# Playwright backend


class PlaywrightBackend:
    """The only implementation that really opens a browser. Imported lazily on purpose."""

    async def read(
        self,
        url: str,
        *,
        timeout: float,
        max_redirects: int,
        credentials: BrowserCredentials | None,
    ) -> FetchedPage:
        try:
            from playwright.async_api import (
                Error as PlaywrightError,
            )
            from playwright.async_api import (
                TimeoutError as PlaywrightTimeoutError,
            )
            from playwright.async_api import (
                async_playwright,
            )
        except ImportError as exc:
            raise BrowserUnavailable("playwright is not installed in this deployment") from exc

        domains = allowed_domains()
        resolved: dict[str, bool] = {}

        async def host_is_public(host: str) -> bool:
            try:
                ipaddress.ip_address(host)
                return _is_public_ip(ipaddress.ip_address(host))
            except ValueError:
                pass
            if host in resolved:
                return resolved[host]
            try:
                infos = await asyncio.get_running_loop().getaddrinfo(host, None)
            except OSError:
                resolved[host] = False
                return False
            ok = bool(infos) and all(
                _is_public_ip(ipaddress.ip_address(info[4][0])) for info in infos
            )
            resolved[host] = ok
            return ok

        try:
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True)
                context = await browser.new_context(
                    accept_downloads=True,
                    storage_state=credentials.storage_state if credentials else None,
                )
                try:
                    if credentials and credentials.cookies:
                        await context.add_cookies(list(credentials.cookies))

                    async def guard(route) -> None:
                        request = route.request
                        try:
                            validate_target(request.url, domains=domains)
                        except ApiError:
                            await route.abort("blockedbyclient")
                            return
                        if request.is_navigation_request():
                            host = _normalize_hostname(urlsplit(request.url).hostname or "")
                            if not await host_is_public(host):
                                await route.abort("blockedbyclient")
                                return
                        await route.continue_()

                    await context.route("**/*", guard)
                    page = await context.new_page()
                    redirects = {"seen": 0}

                    def count_redirect(response) -> None:
                        if (
                            response.request.is_navigation_request()
                            and response.status in {301, 302, 303, 307, 308}
                        ):
                            redirects["seen"] += 1

                    page.on("response", count_redirect)
                    response = await page.goto(
                        url, wait_until="domcontentloaded", timeout=int(timeout * 1000)
                    )
                    if response is None:
                        raise BrowserParseError("the navigation produced no response")
                    if redirects["seen"] > max_redirects:
                        raise BrowserBlocked("the page redirected too many times")
                    final_url = validate_target(page.url, domains=domains)
                    content_type = (response.headers.get("content-type") or "").lower()
                    if content_type and not (
                        content_type.startswith("text/")
                        or "html" in content_type
                        or "xml" in content_type
                    ):
                        body = await response.body()
                        if len(body) > get_settings().browser_download_max_bytes:
                            raise BrowserParseError("the downloaded file is too large to stage")
                        name = _download_name(final_url, content_type)
                        return FetchedPage(
                            final_url=final_url,
                            downloads=(
                                FetchedDownload(
                                    filename=name,
                                    content=bytes(body),
                                    media_type=content_type.split(";")[0].strip()
                                    or "application/octet-stream",
                                ),
                            ),
                        )
                    title = (await page.title())[:MAX_TITLE_CHARS]
                    text = await page.evaluate(
                        """() => {
                          const main = document.querySelector('article')
                            || document.querySelector('main')
                            || document.body;
                          return main ? (main.innerText || '') : '';
                        }"""
                    )
                    screenshot = await page.screenshot(type="png")
                    return FetchedPage(
                        final_url=final_url,
                        title=title,
                        text=str(text or ""),
                        screenshot=bytes(screenshot),
                    )
                finally:
                    await context.close()
                    await browser.close()
        except PlaywrightTimeoutError as exc:
            raise BrowserTimeout("the page did not load before the timeout") from exc
        except BrowserError:
            raise
        except PlaywrightError as exc:
            raise BrowserParseError("the browser could not load this page") from exc


def _download_name(url: str, content_type: str) -> str:
    name = urlsplit(url).path.rsplit("/", 1)[-1] or "download.bin"
    name = "".join(char for char in name if ord(char) >= 0x20 and ord(char) != 0x7F)
    if "." not in name:
        name += ".pdf" if "pdf" in content_type else ".bin"
    return name[-255:]


def default_backend() -> BrowserBackend:
    return PlaywrightBackend()


# --------------------------------------------------------------------------------------
# Persistence helpers


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _artifact_key(
    project: Project, fetch_id: uuid.UUID, artifact_id: uuid.UUID, suffix: str
) -> str:
    return (
        f"ws/{project.workspace_id}/pr/{project.id}/browser/{fetch_id}/{artifact_id}{suffix}"
    )


def _put_bytes(key: str, data: bytes) -> None:
    scratch = storage.temp_dir() / f"{uuid.uuid4().hex}.browser"
    try:
        scratch.write_bytes(data)
        storage.put_file(key, scratch)
    finally:
        scratch.unlink(missing_ok=True)


def read_artifact_bytes(artifact: BrowserArtifact, target: Path) -> bytes:
    """Read a stored screenshot or download, verifying size and SHA-256."""
    try:
        path = storage.materialize_pdf(
            artifact.storage_key, target, artifact.size_bytes, artifact.sha256
        )
        return path.read_bytes()
    except (ApiError, OSError) as exc:
        raise ApiError(410, "browser_artifact_missing", "stored artifact is unavailable") from exc


def store_artifact(
    db: Session,
    fetch: BrowserFetch,
    project: Project,
    *,
    kind: str,
    data: bytes,
    media_type: str,
    filename: str | None = None,
    import_status: str | None = None,
) -> BrowserArtifact:
    artifact_id = uuid.uuid4()
    suffix = ".png" if kind == "screenshot" else ".bin"
    key = _artifact_key(project, fetch.id, artifact_id, suffix)
    _put_bytes(key, data)
    row = BrowserArtifact(
        id=artifact_id,
        fetch_id=fetch.id,
        project_id=project.id,
        kind=kind,
        filename=filename,
        media_type=media_type,
        size_bytes=len(data),
        sha256=_sha256(data),
        storage_key=key,
        import_status=import_status,
    )
    db.add(row)
    db.flush()
    return row


def _record_failure(
    db: Session,
    project: Project,
    user: User,
    requested_url: str,
    code: str,
    message: str,
) -> BrowserFetch:
    row = BrowserFetch(
        workspace_id=project.workspace_id,
        project_id=project.id,
        created_by=user.id,
        requested_url=requested_url[:MAX_URL_CHARS],
        status="failed",
        error_code=code[:48],
        error_message=message[:500],
        fetched_at=datetime.now(UTC),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _enforce_rate_limit(db: Session, user: User) -> None:
    since = datetime.now(UTC) - timedelta(minutes=1)
    used = (
        db.scalar(
            select(func.count())
            .select_from(BrowserFetch)
            .where(BrowserFetch.created_by == user.id, BrowserFetch.created_at >= since)
        )
        or 0
    )
    if used >= get_settings().browser_user_per_minute:
        raise ApiError(429, "browser_rate_limited", "too many browser reads; try again shortly")


# --------------------------------------------------------------------------------------
# Service


def read_page(
    db: Session,
    user: User,
    project_id: uuid.UUID,
    url: str,
    *,
    timeout_seconds: float | None = None,
    max_redirects: int | None = None,
    backend: BrowserBackend | None = None,
    store: CredentialStore | None = None,
) -> BrowserFetch:
    """Fetch one URL and persist bounded output. Requires member role and an active project."""
    from researchos.security import require_writable_project

    project = require_writable_project(db, user, project_id)
    domains = allowed_domains()
    requested = validate_target(url, domains=domains)
    _enforce_rate_limit(db, user)

    timeout = timeout_seconds or get_settings().browser_timeout_seconds
    timeout = max(0.1, min(float(timeout), MAX_TIMEOUT_SECONDS))
    redirects = MAX_REDIRECTS if max_redirects is None else max(0, min(max_redirects, 10))
    credentials = (store or credential_store()).load(user.id, project_id)
    browser = backend or default_backend()

    try:
        page = asyncio.run(
            browser.read(
                requested,
                timeout=timeout,
                max_redirects=redirects,
                credentials=credentials,
            )
        )
    except BrowserError as exc:
        fetch = _record_failure(db, project, user, requested, exc.code, exc.message)
        raise ApiError(
            exc.status,
            exc.code,
            exc.message,
            {"fetch_id": str(fetch.id), "content_available": False, "research_absence": False},
        ) from exc
    except Exception as exc:  # noqa: BLE001 - an unexpected backend failure is still no content
        log.warning("browser backend crashed (%s)", type(exc).__name__)
        fetch = _record_failure(
            db, project, user, requested, "browser_failed", "the browser backend failed"
        )
        raise ApiError(
            502,
            "browser_failed",
            "the browser backend failed",
            {"fetch_id": str(fetch.id), "content_available": False, "research_absence": False},
        ) from exc

    try:
        final_url = validate_target(page.final_url, domains=domains)
    except ApiError as exc:
        fetch = _record_failure(db, project, user, requested, exc.code, exc.message)
        raise ApiError(
            exc.status,
            exc.code,
            exc.message,
            {"fetch_id": str(fetch.id), "content_available": False, "research_absence": False},
        ) from exc

    max_text = min(get_settings().browser_max_text_chars, 100_000)
    raw_text = page.text or ""
    text = raw_text[:max_text]
    row = BrowserFetch(
        workspace_id=project.workspace_id,
        project_id=project.id,
        created_by=user.id,
        requested_url=requested,
        final_url=final_url,
        title=(page.title or "")[:MAX_TITLE_CHARS] or None,
        text=text or None,
        text_truncated=len(raw_text) > max_text,
        status="succeeded",
        fetched_at=datetime.now(UTC),
    )
    db.add(row)
    db.flush()

    screenshot_limit = min(
        get_settings().browser_screenshot_max_bytes, MAX_SCREENSHOT_BYTES
    )
    if page.screenshot and 0 < len(page.screenshot) <= screenshot_limit:
        try:
            store_artifact(
                db,
                row,
                project,
                kind="screenshot",
                data=page.screenshot,
                media_type="image/png",
            )
        except (ApiError, OSError) as exc:
            db.rollback()
            raise ApiError(
                503, "storage_unavailable", "the screenshot could not be stored"
            ) from exc
    download_limit = min(get_settings().browser_download_max_bytes, MAX_DOWNLOAD_BYTES)
    for download in page.downloads[:MAX_DOWNLOADS]:
        if not download.content or len(download.content) > download_limit:
            continue
        try:
            store_artifact(
                db,
                row,
                project,
                kind="download",
                data=download.content,
                media_type=download.media_type or "application/octet-stream",
                filename=_safe_filename(download.filename),
                import_status="staged",
            )
        except (ApiError, OSError) as exc:
            db.rollback()
            raise ApiError(
                503, "storage_unavailable", "the download could not be staged"
            ) from exc
    db.commit()
    db.refresh(row)
    return row


def _safe_filename(raw: str | None) -> str:
    name = (raw or "download.bin").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if ord(char) >= 0x20 and ord(char) != 0x7F)
    return name.strip()[-255:] or "download.bin"


def fetch_artifacts(db: Session, fetch_id: uuid.UUID) -> tuple[BrowserArtifact | None, list]:
    rows = list(
        db.scalars(
            select(BrowserArtifact)
            .where(BrowserArtifact.fetch_id == fetch_id)
            .order_by(BrowserArtifact.created_at, BrowserArtifact.id)
        )
    )
    screenshot = next((row for row in rows if row.kind == "screenshot"), None)
    downloads = [row for row in rows if row.kind == "download"]
    return screenshot, downloads


# --------------------------------------------------------------------------------------
# Agent tool exposure

BROWSER_READ_TOOL = register_tool(
    ToolSpec(
        name="browser.read",
        description=(
            "Read one public http(s) page in an isolated Playwright context and return the "
            "final URL, title, bounded main text, UTC fetch time, screenshot artifact and "
            "staged downloads. Never fabricates content; a failure means no content was "
            "obtained, not that no relevant research exists."
        ),
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["url"],
            "properties": {
                # project_id, actor and role come from the execution context, never the model.
                "url": {"type": "string", "maxLength": MAX_URL_CHARS},
                "timeout_seconds": {
                    "type": "number",
                    "minimum": 0.1,
                    "maximum": MAX_TIMEOUT_SECONDS,
                },
                "max_redirects": {"type": "integer", "minimum": 0, "maximum": 10},
            },
        },
        output_schema={
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["succeeded", "failed"]},
                "fetch_id": {"type": "string", "format": "uuid"},
                "final_url": {"type": "string"},
                "title": {"type": "string"},
                "text": {"type": "string"},
                "fetched_at": {"type": "string", "format": "date-time"},
                "source": {"type": "object"},
                "content_available": {"type": "boolean"},
                "error_code": {"type": "string"},
            },
        },
        capabilities=("project.member", "external.network"),
        timeout_seconds=MAX_TIMEOUT_SECONDS,
        side_effect_level="external_read",
        budget={
            "max_calls_per_minute": 10,
            "max_text_chars": MAX_TEXT_CHARS,
            "max_redirects": MAX_REDIRECTS,
            "max_download_bytes": MAX_DOWNLOAD_BYTES,
            "max_screenshot_bytes": MAX_SCREENSHOT_BYTES,
        },
    )
)


def read_tool(db: Session, user: User, project_id: uuid.UUID, arguments: dict) -> dict:
    """Agent-facing entry point. The server validates the project role and URL again."""
    if not isinstance(arguments, dict):
        return {
            "status": "failed",
            "error_code": "invalid_tool_arguments",
            "content_available": False,
        }
    url = arguments.get("url")
    timeout = arguments.get("timeout_seconds")
    redirects = arguments.get("max_redirects")
    valid = (
        isinstance(url, str)
        and set(arguments) <= {"url", "timeout_seconds", "max_redirects"}
        and (timeout is None or (isinstance(timeout, (int, float)) and 0 < timeout <= 30))
        and (
            redirects is None
            or (
                isinstance(redirects, int)
                and not isinstance(redirects, bool)
                and 0 <= redirects <= 10
            )
        )
    )
    if not valid:
        return {
            "status": "failed",
            "error_code": "invalid_tool_arguments",
            "content_available": False,
        }
    assert isinstance(url, str)
    try:
        fetch = read_page(
            db,
            user,
            project_id,
            url,
            timeout_seconds=timeout,
            max_redirects=redirects,
        )
    except ApiError as exc:
        return {
            "status": "failed",
            "fetch_id": exc.details.get("fetch_id"),
            "error_code": exc.code,
            "content_available": False,
            "research_absence": False,
        }
    screenshot, downloads = fetch_artifacts(db, fetch.id)
    return {
        "status": fetch.status,
        "fetch_id": str(fetch.id),
        "final_url": fetch.final_url,
        "title": fetch.title,
        "text": fetch.text,
        "fetched_at": fetch.fetched_at.isoformat(),
        "source": {
            "kind": "web_page",
            "url": fetch.requested_url,
            "final_url": fetch.final_url,
            "title": fetch.title,
            "fetched_at": fetch.fetched_at.isoformat(),
        },
        "screenshot_artifact_id": str(screenshot.id) if screenshot else None,
        "downloads": [
            {"id": str(item.id), "filename": item.filename, "import_status": item.import_status}
            for item in downloads
        ],
        "content_available": True,
    }
