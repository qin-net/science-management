"""Policy, credential-store and Playwright-driver branches without a real browser."""

import asyncio
import json
import sys
import types
import uuid
from types import SimpleNamespace

import pytest

from researchos import browser_worker, storage
from researchos.browser_worker import (
    BrowserBlocked,
    BrowserCredentials,
    BrowserParseError,
    BrowserTimeout,
    BrowserUnavailable,
    FetchedDownload,
    FetchedPage,
    LocalCredentialStore,
    PlaywrightBackend,
    read_artifact_bytes,
    read_page,
    validate_target,
)
from researchos.db import session_factory
from researchos.errors import ApiError
from researchos.models import Project, User


def _code(callable_, *args, **kwargs) -> str:
    with pytest.raises(ApiError) as caught:
        callable_(*args, **kwargs)
    return caught.value.code


def test_validate_target_rejects_every_malformed_url():
    assert validate_target(" HTTP://Example.COM/a?b=1#frag ") == "http://example.com/a?b=1"
    assert _code(validate_target, 42) == "browser_url_invalid"
    assert _code(validate_target, "   ") == "browser_url_invalid"
    assert _code(validate_target, "https://example.com/" + "a" * 2100) == "browser_url_invalid"
    assert _code(validate_target, "https://example.com/\x01") == "browser_url_invalid"
    assert _code(validate_target, "https://example.com\\path") == "browser_url_invalid"
    assert _code(validate_target, "https://example.com:bad/") == "browser_url_invalid"
    assert _code(validate_target, "ftp://example.com/") == "browser_scheme_blocked"
    assert _code(validate_target, "https://u:p@example.com/") == "browser_url_invalid"
    assert _code(validate_target, "https://") == "browser_url_invalid"
    assert _code(validate_target, "http://localhost/") == "browser_host_blocked"
    assert _code(validate_target, "http://10.0.0.1/") == "browser_host_blocked"
    assert _code(validate_target, "http://2130706433/") == "browser_host_blocked"
    assert _code(validate_target, "http://example.com/", domains=("other.org",)) == (
        "browser_domain_not_allowed"
    )
    assert validate_target(
        "http://[2606:4700:4700::1111]/x", domains=()
    ) == "http://[2606:4700:4700::1111]/x"


def test_normalize_hostname_handles_brackets_empty_and_invalid_idna():
    assert browser_worker._normalize_hostname("[::1]") == "::1"
    with pytest.raises(ApiError) as empty:
        browser_worker._normalize_hostname("  ")
    assert empty.value.code == "browser_url_invalid"
    with pytest.raises(ApiError) as invalid:
        browser_worker._normalize_hostname("\ud800bad")
    assert invalid.value.code == "browser_url_invalid"
    assert browser_worker._is_public_ip(__import__("ipaddress").IPv6Address("::ffff:8.8.8.8"))


def test_local_credential_store_roundtrip_and_corruption(tmp_path):
    store = LocalCredentialStore(tmp_path)
    user, project = uuid.uuid4(), uuid.uuid4()
    assert store.load(user, project) is None

    store.save(user, project, BrowserCredentials(({"name": "a"},), {"state": 1}))
    assert store.load(user, project) == BrowserCredentials(({"name": "a"},), {"state": 1})

    path = store._path(user, project)
    path.write_text("{bad", encoding="utf-8")
    assert store.load(user, project) is None
    path.write_text(json.dumps([1, 2]), encoding="utf-8")
    assert store.load(user, project) is None

    store.delete(user, project)
    assert not path.exists()


def test_local_credential_store_tolerates_chmod_failure(tmp_path, monkeypatch):
    store = LocalCredentialStore(tmp_path)
    calls = {"n": 0}

    def chmod(*_args, **_kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("read-only parent")

    monkeypatch.setattr(browser_worker.os, "chmod", chmod)
    store.save(uuid.uuid4(), uuid.uuid4(), BrowserCredentials())


# --------------------------------------------------------------------------------------
# Playwright driver with a small in-process double


class _FakeTimeout(Exception):
    pass


class _FakeError(Exception):
    pass


class _Response:
    def __init__(self, status=200, headers=None, body=b"", url="https://example.com/"):
        self.status = status
        self.headers = headers if headers is not None else {"content-type": "text/html"}
        self._body = body
        self.request = SimpleNamespace(url=url)

    async def body(self):
        return self._body


class _Page:
    def __init__(self, response, final_url="https://example.com/page"):
        self.response = response
        self.url = final_url
        self.handlers = {}

    def on(self, event, handler):
        self.handlers[event] = handler

    async def goto(self, url, wait_until=None, timeout=None):
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    async def title(self):
        return "Example title"

    async def evaluate(self, _script):
        return "main text"

    async def screenshot(self, type):
        return b"\x89PNG\r\n\x1a\nshot"


class _Context:
    def __init__(self, page):
        self.page = page
        self.added = []
        self.routes = []
        self.closed = False

    async def add_cookies(self, cookies):
        self.added.extend(cookies)

    async def route(self, pattern, handler):
        self.routes.append((pattern, handler))

    async def new_page(self):
        return self.page

    async def close(self):
        self.closed = True


class _Browser:
    def __init__(self, context):
        self.context = context
        self.kwargs = None
        self.closed = False

    async def new_context(self, **kwargs):
        self.kwargs = kwargs
        return self.context

    async def close(self):
        self.closed = True


class _Chromium:
    def __init__(self, browser):
        self.browser = browser

    async def launch(self, headless=True):
        assert headless is True
        return self.browser


class _Playwright:
    def __init__(self, browser):
        self.chromium = _Chromium(browser)


class _Manager:
    def __init__(self, playwright):
        self.playwright = playwright

    async def __aenter__(self):
        return self.playwright

    async def __aexit__(self, *_exc):
        return False


def _install_playwright(monkeypatch, page, *, final_url="https://example.com/page"):
    context = _Context(page)
    browser = _Browser(context)
    async_api = types.ModuleType("playwright.async_api")
    async_api.Error = _FakeError
    async_api.TimeoutError = _FakeTimeout
    async_api.async_playwright = lambda: _Manager(_Playwright(browser))
    playwright = types.ModuleType("playwright")
    playwright.async_api = async_api
    monkeypatch.setitem(sys.modules, "playwright", playwright)
    monkeypatch.setitem(sys.modules, "playwright.async_api", async_api)
    return context


def test_playwright_success_download_and_credentials(monkeypatch):
    response = _Response()
    response.request.is_navigation_request = lambda: True
    context = _install_playwright(monkeypatch, _Page(response))
    backend = PlaywrightBackend()
    credentials = BrowserCredentials(({"name": "sid"},), {"state": 1})
    fetched = asyncio.run(
        backend.read(
            "https://example.com/page", timeout=5, max_redirects=5, credentials=credentials
        )
    )
    assert fetched.final_url == "https://example.com/page"
    assert fetched.title == "Example title" and fetched.text == "main text"
    assert fetched.screenshot.startswith(b"\x89PNG")
    assert context.added == [{"name": "sid"}]

    download_context = _install_playwright(
        monkeypatch,
        _Page(
            _Response(headers={"content-type": "application/pdf"}, body=b"%PDF-1"),
            final_url="https://example.com/file.pdf",
        ),
    )
    downloaded = asyncio.run(
        backend.read("https://example.com/file.pdf", timeout=5, max_redirects=5, credentials=None)
    )
    assert downloaded.downloads[0].filename == "file.pdf"
    assert downloaded.downloads[0].media_type == "application/pdf"
    assert download_context.closed


def test_playwright_download_limits(monkeypatch, settings):
    _install_playwright(
        monkeypatch, _Page(_Response(headers={"content-type": "application/pdf"}, body=b"%PDF-1"))
    )
    settings.set(browser_download_max_bytes=2)
    with pytest.raises(BrowserParseError, match="too large"):
        asyncio.run(
            PlaywrightBackend().read(
                "https://example.com/x", timeout=5, max_redirects=2, credentials=None
            )
        )


class _Route:
    def __init__(self, url, navigation=True):
        self.request = SimpleNamespace(
            url=url, is_navigation_request=lambda: navigation
        )
        self.aborted = None
        self.continued = False

    async def abort(self, reason):
        self.aborted = reason

    async def continue_(self):
        self.continued = True


def test_playwright_route_guard_blocks_private_and_checks_public_dns(monkeypatch):
    context = _install_playwright(monkeypatch, _Page(_Response()))
    asyncio.run(
        PlaywrightBackend().read(
            "https://example.com/", timeout=5, max_redirects=5, credentials=None
        )
    )
    guard = context.routes[0][1]

    private = _Route("http://127.0.0.1/")
    asyncio.run(guard(private))
    assert private.aborted == "blockedbyclient"

    class Loop:
        async def getaddrinfo(self, _host, _port):
            return [(None, None, None, None, ("93.184.216.34", 0))]

    monkeypatch.setattr(browser_worker.asyncio, "get_running_loop", lambda: Loop())
    public = _Route("https://example.com/x")
    asyncio.run(guard(public))
    assert public.continued

    asset = _Route("https://example.com/app.js", navigation=False)
    asyncio.run(guard(asset))
    assert asset.continued

    class DeadLoop:
        async def getaddrinfo(self, _host, _port):
            raise OSError("nxdomain")

    monkeypatch.setattr(browser_worker.asyncio, "get_running_loop", lambda: DeadLoop())
    dead = _Route("https://dead.example/x")
    asyncio.run(guard(dead))
    assert dead.aborted == "blockedbyclient"


def test_playwright_rejects_excessive_redirects(monkeypatch):
    class RedirectingPage(_Page):
        async def goto(self, *a, **k):
            response = _Response(status=302)
            response.request.is_navigation_request = lambda: True
            for _ in range(2):
                self.handlers["response"](response)
            return _Response()

    page = RedirectingPage(_Response())
    _install_playwright(monkeypatch, page)
    with pytest.raises(BrowserBlocked):
        asyncio.run(
            PlaywrightBackend().read(
                "https://example.com/", timeout=5, max_redirects=1, credentials=None
            )
        )


def test_playwright_timeout_error_and_missing_response(monkeypatch):
    _install_playwright(monkeypatch, _Page(_FakeTimeout()))
    with pytest.raises(BrowserTimeout):
        asyncio.run(
            PlaywrightBackend().read(
                "https://example.com/", timeout=1, max_redirects=1, credentials=None
            )
        )

    class NoResponse(_Page):
        async def goto(self, *a, **k):
            return None

    _install_playwright(monkeypatch, NoResponse(None))
    with pytest.raises(BrowserParseError, match="no response"):
        asyncio.run(
            PlaywrightBackend().read(
                "https://example.com/", timeout=1, max_redirects=1, credentials=None
            )
        )


def test_playwright_generic_error_and_invalid_final_url(monkeypatch):
    _install_playwright(monkeypatch, _Page(_FakeError()))
    with pytest.raises(BrowserParseError):
        asyncio.run(
            PlaywrightBackend().read(
                "https://example.com/", timeout=1, max_redirects=1, credentials=None
            )
        )

    _install_playwright(monkeypatch, _Page(_Response(), final_url="http://127.0.0.1/private"))
    with pytest.raises(ApiError) as blocked:
        asyncio.run(
            PlaywrightBackend().read(
                "https://example.com/", timeout=1, max_redirects=1, credentials=None
            )
        )
    assert blocked.value.code == "browser_host_blocked"


def test_playwright_requires_the_dependency(monkeypatch):
    monkeypatch.setitem(sys.modules, "playwright.async_api", None)
    with pytest.raises(BrowserUnavailable):
        asyncio.run(
            PlaywrightBackend().read(
                "https://example.com/", timeout=1, max_redirects=1, credentials=None
            )
        )


def test_download_name_rules():
    assert browser_worker._download_name("https://x/y", "application/pdf") == "y.pdf"
    assert browser_worker._download_name("https://x/", "text/plain") == "download.bin"
    assert browser_worker._download_name("https://x/a.bin", "text/plain") == "a.bin"


# --------------------------------------------------------------------------------------
# read_page failure mapping


class _Backend:
    def __init__(self, result):
        self.result = result

    async def read(self, *_args, **_kwargs):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _context(owner, project_id: str):
    db = session_factory()()
    project = db.get_one(Project, uuid.UUID(project_id))
    user = db.get_one(User, uuid.UUID(owner.user["id"]))
    assert project and user
    return db


def test_read_page_maps_unexpected_backend_crashes(owner):
    project_id = owner.new_project()["id"]
    db = _context(owner, project_id)
    try:
        with pytest.raises(ApiError) as crash:
            read_page(
                db,
                db.get_one(User, uuid.UUID(owner.user["id"])),
                uuid.UUID(project_id),
                "https://example.com/",
                backend=_Backend(ValueError("boom")),
                store=SimpleNamespace(load=lambda *_a: None),
            )
        assert crash.value.status ==502
        assert crash.value.code == "browser_failed"
    finally:
        db.close()


def test_read_page_reports_storage_failures(owner, monkeypatch):
    project_id = owner.new_project()["id"]
    db = _context(owner, project_id)
    user = db.get_one(User, uuid.UUID(owner.user["id"]))

    def failing(*_a, **_k):
        raise ApiError(503, "storage_unavailable", "down")

    monkeypatch.setattr(browser_worker, "store_artifact", failing)
    page = FetchedPage(final_url="https://example.com/", screenshot=b"\x89PNG\r\n\x1a\nx")
    try:
        with pytest.raises(ApiError) as screenshot:
            read_page(
                db,
                user,
                uuid.UUID(project_id),
                "https://example.com/",
                backend=_Backend(page),
                store=SimpleNamespace(load=lambda *_a: None),
            )
        assert screenshot.value.status ==503

        download = FetchedPage(
            final_url="https://example.com/",
            downloads=(FetchedDownload("a.pdf", b"%PDF-1"),),
        )
        with pytest.raises(ApiError) as staged:
            read_page(
                db,
                user,
                uuid.UUID(project_id),
                "https://example.com/",
                backend=_Backend(download),
                store=SimpleNamespace(load=lambda *_a: None),
            )
        assert staged.value.status ==503
    finally:
        db.close()


def test_read_artifact_bytes_maps_missing_objects(monkeypatch, tmp_path):
    artifact = SimpleNamespace(storage_key="k", size_bytes=1, sha256="x")

    def missing(*_a, **_k):
        raise ApiError(410, "file_missing", "gone")

    monkeypatch.setattr(storage, "materialize_pdf", missing)
    with pytest.raises(ApiError) as gone:
        read_artifact_bytes(artifact, tmp_path / "target")
    assert gone.value.code == "browser_artifact_missing"
