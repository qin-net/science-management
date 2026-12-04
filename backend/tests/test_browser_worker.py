"""B1-B12 in specs/browser-worker.md, against real PostgreSQL and a fake browser backend.

No test launches Playwright or reaches the network. The backend is replaced through the
same FastAPI dependency the production router uses.
"""

import uuid

import pytest
from sqlalchemy import func, select

from researchos import browser_worker as worker
from researchos.api import browser as browser_api
from researchos.db import session_factory
from researchos.main import app
from researchos.models import BrowserArtifact, BrowserFetch, Paper, ResearchEvidence
from tests.conftest import add_member
from tests.pdf_samples import single_page_pdf

PNG = b"\x89PNG\r\n\x1a\nnot-a-real-image"
DEFAULT_FINAL = "https://example.org/final"


class FakeBrowser:
    """Records the call it received and returns a canned page or a canned failure."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.reply = worker.FetchedPage(
            final_url=DEFAULT_FINAL,
            title="Example title",
            text="Example body text",
            screenshot=PNG,
        )
        self.error: Exception | None = None

    async def read(self, url, *, timeout, max_redirects, credentials):
        self.calls.append(
            {
                "url": url,
                "timeout": timeout,
                "max_redirects": max_redirects,
                "credentials": credentials,
            }
        )
        if self.error is not None:
            raise self.error
        return self.reply


@pytest.fixture
def fake() -> FakeBrowser:
    backend = FakeBrowser()
    app.dependency_overrides[browser_api.get_browser_backend] = lambda: backend
    yield backend
    app.dependency_overrides.pop(browser_api.get_browser_backend, None)


def read(account, project: str, url: str, **body):
    return account.client.post(
        f"/api/v1/projects/{project}/browser-fetches", json={"url": url, **body}
    )


def count(model) -> int:
    with session_factory()() as db:
        return db.scalar(select(func.count()).select_from(model)) or 0


def test_b1_read_bounds_text_and_returns_utc_source_and_screenshot(owner, fake):
    project = owner.new_project()["id"]
    fake.reply = worker.FetchedPage(
        final_url="https://example.org/final#fragment",
        title="T" * 600,
        text="x" * 25_000,
        screenshot=PNG,
    )

    response = read(owner, project, "https://example.org/start?q=1#old")

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "succeeded"
    assert body["requested_url"] == "https://example.org/start?q=1"
    assert body["final_url"] == "https://example.org/final"
    assert body["title"] == "T" * 500
    assert body["text"] == "x" * 20_000
    assert body["text_truncated"] is True
    assert body["fetched_at"].endswith(("Z", "+00:00"))
    assert body["source"] == {
        "kind": "web_page",
        "fetch_id": body["id"],
        "project_id": project,
        "url": "https://example.org/start?q=1",
        "final_url": "https://example.org/final",
        "title": "T" * 500,
        "fetched_at": body["fetched_at"],
    }
    assert body["screenshot"]["kind"] == "screenshot"
    assert body["screenshot"]["size_bytes"] == len(PNG)
    assert body["downloads"] == []
    assert response.headers["cache-control"] == "private, no-store"

    call = fake.calls[0]
    assert call["url"] == "https://example.org/start?q=1"
    assert call["timeout"] == 15.0
    assert call["max_redirects"] == 5
    assert call["credentials"] is None

    again = owner.client.get(f"/api/v1/projects/{project}/browser-fetches/{body['id']}")
    assert again.status_code == 200, again.text
    assert again.json() == body
    assert again.headers["cache-control"] == "private, no-store"

    image = owner.client.get(
        f"/api/v1/projects/{project}/browser-fetches/{body['id']}/screenshot"
    )
    assert image.status_code == 200, image.text
    assert image.content == PNG
    assert image.headers["content-type"].startswith("image/png")
    assert image.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize(
    ("url", "status", "code"),
    [
        ("ftp://example.org/paper", 400, "browser_scheme_blocked"),
        ("file:///etc/passwd", 400, "browser_scheme_blocked"),
        ("http://127.0.0.1/", 403, "browser_host_blocked"),
        ("http://10.0.0.5/", 403, "browser_host_blocked"),
        ("http://192.168.1.10/", 403, "browser_host_blocked"),
        ("http://169.254.169.254/latest/meta-data", 403, "browser_host_blocked"),
        ("http://2130706433/", 403, "browser_host_blocked"),
        ("http://0x7f000001/", 403, "browser_host_blocked"),
        ("http://[::1]/", 403, "browser_host_blocked"),
        ("http://localhost:3000/", 403, "browser_host_blocked"),
        ("http://metadata.google.internal/", 403, "browser_host_blocked"),
        ("https://user:secret@example.org/", 400, "browser_url_invalid"),
    ],
)
def test_b2_policy_blocks_scheme_private_and_metadata_hosts(
    owner, fake, url, status, code
):
    project = owner.new_project()["id"]
    response = read(owner, project, url)
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code
    assert fake.calls == []
    assert count(BrowserFetch) == 0


def test_b3_allowed_domains_are_optional_and_enforced(owner, fake, settings):
    project = owner.new_project()["id"]
    settings.set(browser_allowed_domains="example.org")

    blocked = read(owner, project, "https://other.example.com/page")
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["error"]["code"] == "browser_domain_not_allowed"
    assert fake.calls == []

    allowed = read(owner, project, "https://sub.example.org/page")
    assert allowed.status_code == 201, allowed.text
    assert fake.calls[-1]["url"] == "https://sub.example.org/page"


def test_b4_timeout_is_structured_no_content_not_no_research(owner, fake):
    project = owner.new_project()["id"]
    fake.error = worker.BrowserTimeout("the page did not load before the timeout")

    response = read(owner, project, "https://example.org/slow")

    assert response.status_code == 504, response.text
    error = response.json()["error"]
    assert error["code"] == "browser_timeout"
    assert error["details"]["content_available"] is False
    assert error["details"]["research_absence"] is False
    fetch_id = error["details"]["fetch_id"]
    assert fetch_id

    row = owner.client.get(f"/api/v1/projects/{project}/browser-fetches/{fetch_id}")
    assert row.status_code == 200, row.text
    payload = row.json()
    assert payload["status"] == "failed"
    assert payload["text"] is None
    assert payload["final_url"] is None
    assert payload["screenshot"] is None
    assert payload["downloads"] == []
    assert payload["error_code"] == "browser_timeout"
    assert count(BrowserArtifact) == 0
    assert count(ResearchEvidence) == 0
    assert count(Paper) == 0


def test_b5_final_url_is_revalidated_and_max_redirects_reaches_backend(owner, fake):
    project = owner.new_project()["id"]
    fake.reply = worker.FetchedPage(final_url="https://example.org/landing", text="ok")

    redirected = read(owner, project, "https://example.org/jump", max_redirects=2)
    assert redirected.status_code == 201, redirected.text
    assert redirected.json()["final_url"] == "https://example.org/landing"
    assert fake.calls[-1]["max_redirects"] == 2

    fake.reply = worker.FetchedPage(
        final_url="http://10.1.2.3/internal", text="must never be stored"
    )
    blocked = read(owner, project, "https://example.org/redirects-to-intranet")
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["error"]["code"] == "browser_host_blocked"
    fetch_id = blocked.json()["error"]["details"]["fetch_id"]
    stored = owner.client.get(
        f"/api/v1/projects/{project}/browser-fetches/{fetch_id}"
    ).json()
    assert stored["status"] == "failed"
    assert stored["text"] is None
    assert "must never be stored" not in str(stored)


def test_b6_permissions_viewer_outsider_and_archived(owner, outsider, fake):
    project = owner.new_project()
    viewer = add_member(owner, "viewer")

    assert read(viewer, project["id"], "https://example.org/a").status_code == 403
    assert fake.calls == []
    assert read(outsider, project["id"], "https://example.org/a").status_code == 404
    assert fake.calls == []

    created = read(owner, project["id"], "https://example.org/a")
    assert created.status_code == 201, created.text
    fetch_id = created.json()["id"]

    assert viewer.client.get(
        f"/api/v1/projects/{project['id']}/browser-fetches/{fetch_id}"
    ).status_code == 200
    assert outsider.client.get(
        f"/api/v1/projects/{project['id']}/browser-fetches/{fetch_id}"
    ).status_code == 404

    archived = owner.client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert archived.status_code == 200, archived.text
    assert read(owner, project["id"], "https://example.org/b").status_code == 409
    assert viewer.client.get(
        f"/api/v1/projects/{project['id']}/browser-fetches/{fetch_id}"
    ).status_code == 200


def test_b7_credentials_are_per_user_and_per_project_and_never_echoed(owner, fake):
    project = owner.new_project()["id"]
    other_project = owner.new_project()["id"]
    member = add_member(owner, "member")
    secret = "owner-session-secret"
    worker.save_credentials(
        uuid.UUID(owner.user["id"]),
        uuid.UUID(project),
        cookies=[
            {
                "name": "sid",
                "value": secret,
                "domain": "example.org",
                "path": "/",
            }
        ],
    )

    owner_read = read(owner, project, "https://example.org/private")
    assert owner_read.status_code == 201, owner_read.text
    assert secret not in owner_read.text
    credentials = fake.calls[-1]["credentials"]
    assert credentials is not None
    assert [cookie["value"] for cookie in credentials.cookies] == [secret]

    member_read = read(member, project, "https://example.org/private")
    assert member_read.status_code == 201, member_read.text
    assert fake.calls[-1]["credentials"] is None
    assert secret not in member_read.text

    other = read(owner, other_project, "https://example.org/private")
    assert other.status_code == 201, other.text
    assert fake.calls[-1]["credentials"] is None


def test_b8_failed_fetch_creates_no_evidence_and_no_artifact(owner, fake):
    project = owner.new_project()["id"]
    fake.error = worker.BrowserParseError("the response was not a document")

    response = read(owner, project, "https://example.org/broken")

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "browser_parse_error"
    assert count(ResearchEvidence) == 0
    assert count(BrowserArtifact) == 0
    assert count(Paper) == 0


def test_b9_download_is_staged_then_imported_with_existing_pipeline(owner, fake):
    project = owner.new_project()["id"]
    pdf = single_page_pdf()
    fake.reply = worker.FetchedPage(
        final_url="https://example.org/paper.pdf",
        downloads=(
            worker.FetchedDownload(
                filename="downloaded-paper.pdf", content=pdf, media_type="application/pdf"
            ),
        ),
    )

    staged = read(owner, project, "https://example.org/paper.pdf")
    assert staged.status_code == 201, staged.text
    payload = staged.json()
    assert payload["text"] is None
    download = payload["downloads"][0]
    assert download["filename"] == "downloaded-paper.pdf"
    assert download["import_status"] == "staged"
    assert download["paper_id"] is None
    assert count(Paper) == 0
    assert count(ResearchEvidence) == 0

    file_response = owner.client.get(
        f"/api/v1/projects/{project}/browser-fetches/{payload['id']}"
        f"/downloads/{download['id']}/file"
    )
    assert file_response.status_code == 200, file_response.text
    assert file_response.content == pdf

    imported = owner.client.post(
        f"/api/v1/projects/{project}/browser-fetches/{payload['id']}"
        f"/downloads/{download['id']}/import"
    )
    assert imported.status_code == 201, imported.text
    result = imported.json()
    assert result["import_status"] == "imported"
    assert result["paper_id"]
    assert count(Paper) == 1
    assert count(ResearchEvidence) == 0

    after = owner.client.get(
        f"/api/v1/projects/{project}/browser-fetches/{payload['id']}"
    ).json()
    assert after["downloads"][0]["import_status"] == "imported"
    assert after["downloads"][0]["paper_id"] == result["paper_id"]

    again = owner.client.post(
        f"/api/v1/projects/{project}/browser-fetches/{payload['id']}"
        f"/downloads/{download['id']}/import"
    )
    assert again.status_code == 409, again.text
    assert again.json()["error"]["code"] == "browser_download_not_staged"


def test_b10_non_pdf_download_is_rejected_not_imported(owner, fake):
    project = owner.new_project()["id"]
    fake.reply = worker.FetchedPage(
        final_url="https://example.org/data.bin",
        downloads=(worker.FetchedDownload(filename="data.bin", content=b"not a pdf"),),
    )
    payload = read(owner, project, "https://example.org/data.bin").json()
    download = payload["downloads"][0]

    rejected = owner.client.post(
        f"/api/v1/projects/{project}/browser-fetches/{payload['id']}"
        f"/downloads/{download['id']}/import"
    )
    assert rejected.status_code == 415, rejected.text
    assert rejected.json()["error"]["code"] == "not_a_pdf"
    assert count(Paper) == 0
    after = owner.client.get(
        f"/api/v1/projects/{project}/browser-fetches/{payload['id']}"
    ).json()
    assert after["downloads"][0]["import_status"] == "rejected"


def test_b11_rate_limit_and_bounded_url_length(owner, fake, settings):
    project = owner.new_project()["id"]
    settings.set(browser_user_per_minute=2)

    assert read(owner, project, "https://example.org/1").status_code == 201
    assert read(owner, project, "https://example.org/2").status_code == 201
    limited = read(owner, project, "https://example.org/3")
    assert limited.status_code == 429, limited.text
    assert limited.json()["error"]["code"] == "browser_rate_limited"

    too_long = read(owner, project, "https://example.org/" + "a" * 3000)
    assert too_long.status_code == 422, too_long.text
    assert too_long.json()["error"]["code"] == "validation_error"


def test_b12_tool_spec_has_budget_and_agent_capability():
    from researchos.tools import get_tool

    spec = get_tool("browser.read")
    assert spec.name == "browser.read"
    assert spec.side_effect_level == "external_read"
    assert spec.timeout_seconds == worker.MAX_TIMEOUT_SECONDS
    assert "project.member" in spec.capabilities
    assert spec.budget["max_text_chars"] == worker.MAX_TEXT_CHARS
    assert spec.budget["max_redirects"] == worker.MAX_REDIRECTS
    assert spec.input_schema["required"] == ["url"]
