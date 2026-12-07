"""Tests run against a real PostgreSQL and real PDFs, never SQLite or stubbed parsers.

The server is the embedded one in data/pg-test, or TEST_DATABASE_URL if set. Either way only
the dedicated researchos_test database is touched, so development data is safe.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import psycopg
import pytest
from sqlalchemy.engine import make_url

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
TEST_DB = "researchos_test"
EMPTY_DB = "researchos_test_empty"
EMBEDDED_PGDATA = REPO_ROOT / "data" / "pg-test"
MAX_UPLOAD_MB = 5


def _server_url() -> str:
    configured = os.environ.get("TEST_DATABASE_URL")
    if configured:
        return configured
    import pgserver

    EMBEDDED_PGDATA.mkdir(parents=True, exist_ok=True)
    return pgserver.get_server(EMBEDDED_PGDATA).get_uri()


def _database_url(server_url: str, name: str) -> str:
    url = make_url(server_url).set(drivername="postgresql+psycopg", database=name)
    return url.render_as_string(hide_password=False)


def _recreate(server_url: str, *names: str) -> None:
    plain = make_url(server_url).set(drivername="postgresql")
    with psycopg.connect(plain.render_as_string(hide_password=False), autocommit=True) as conn:
        for name in names:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            conn.execute(f'CREATE DATABASE "{name}"')


from tests.fake_model import FakeModel  # noqa: E402
from tests.fake_upstream import FakeUpstream  # noqa: E402

UPSTREAM = FakeUpstream().start()
MODEL = FakeModel().start()
SERVER_URL = _server_url()
_recreate(SERVER_URL, TEST_DB, EMPTY_DB)
STORAGE_ROOT = Path(tempfile.mkdtemp(prefix="researchos-test-"))

# Settings are read once, so these must be in place before researchos is imported.
os.environ.update(
    DATABASE_URL=_database_url(SERVER_URL, TEST_DB),
    STORAGE_DIR=str(STORAGE_ROOT),
    MAX_UPLOAD_MB=str(MAX_UPLOAD_MB),
    PARSE_RETRY_BASE_SECONDS="0",
    WORKER_POLL_SECONDS="0.1",
    # Redis coordination is optional; the default suite must exercise the fallback paths.
    REDIS_URL="",
    REDIS_PREFIX="researchos-test",
    ALLOW_REGISTRATION="true",
    PARSER_DEFAULT="pdfium",
    DOCLING_PYTHON="",
    # Empty: READ-05 tests replace the client with a local fake; no real GROBID is contacted.
    GROBID_BASE_URL="",
    GROBID_TIMEOUT_SECONDS="2",
    # PaperAgent tests start their own local HTTP/WebSocket fake; never a real service.
    PAPERAGENT_BASE_URL="",
    PAPERAGENT_EMAIL="",
    PAPERAGENT_PASSWORD="",
    PAPERAGENT_TOKEN="",
    LOG_LEVEL="INFO",
    # The literature sources are a local fake (tests/fake_upstream.py), never the internet.
    ARXIV_BASE_URL=f"{UPSTREAM.url}/arxiv",
    OPENALEX_BASE_URL=f"{UPSTREAM.url}/openalex",
    CROSSREF_BASE_URL=f"{UPSTREAM.url}/crossref",
    PUBMED_BASE_URL=f"{UPSTREAM.url}/pubmed",
    DBLP_BASE_URL=f"{UPSTREAM.url}/dblp",
    SEMANTIC_SCHOLAR_BASE_URL=f"{UPSTREAM.url}/semantic_scholar",
    SEMANTIC_SCHOLAR_API_KEY="",
    IEEE_BASE_URL=f"{UPSTREAM.url}/ieee",
    IEEE_API_KEY="",
    ACM_BASE_URL=f"{UPSTREAM.url}/acm",
    # EXTRA-03 source base URLs: the same local fake upstream, never a real service.
    GITHUB_API_BASE_URL=f"{UPSTREAM.url}/github",
    GITHUB_TOKEN="",
    ZENODO_BASE_URL=f"{UPSTREAM.url}/zenodo",
    # AUDIT-11 features are opt-in; individual tests set these via monkeypatch.
    PASSWORD_RESET_SECRET="",
    RESEARCHOS_ADMIN_EMAILS="",
    PASSWORD_RESET_PUBLIC_URL="",
    OPENALEX_API_KEY="",
    CONTACT_EMAIL="",
    SEARCH_SOURCE_TIMEOUT_SECONDS="2",
    SEARCH_MAX_WAIT_SECONDS="3",
    SEARCH_CACHE_TTL_SECONDS="600",
    SEARCH_USER_PER_MINUTE="1000",
    ARXIV_MIN_INTERVAL_SECONDS="0.3",
    # The language model is a local fake (tests/fake_model.py), never the real API.
    ANTHROPIC_API_KEY="test-key-not-a-secret",
    ANTHROPIC_BASE_URL=MODEL.url,
    # Pinned so a developer's own model settings in .env cannot change what the tests expect.
    PRIVATE_EMBEDDING_MODEL_DIR="",
    PAPERQA_ENABLED=os.environ.get("TEST_PAPERQA", "false"),
    MODEL_NAME="claude-sonnet-5-5",
    MODEL_SEND_OUTPUT_CONFIG="true",
    # One attempt: tests assert the exact provider error and the number of calls.
    MODEL_MAX_ATTEMPTS="1",
    MODEL_RETRY_BASE_SECONDS="0",
    MODEL_MAX_OUTPUT_TOKENS="4096",
    MODEL_CONTEXT_CHARS="120000",
    MODEL_USER_PER_MINUTE="1000",
    MODEL_USER_PER_DAY="1000",
    MODEL_TIMEOUT_SECONDS="5",
)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from researchos.db import get_engine  # noqa: E402
from researchos.main import app  # noqa: E402
from researchos.models import Base  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def schema():
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND_DIR, check=True
    )
    yield
    get_engine().dispose()
    shutil.rmtree(STORAGE_ROOT, ignore_errors=True)


@pytest.fixture
def upstream():
    """The fake literature sources, back to their recorded defaults for each test."""
    saved = dict(UPSTREAM.handlers)
    for log in UPSTREAM.seen.values():
        log.clear()
    yield UPSTREAM
    UPSTREAM.handlers.update(saved)


@pytest.fixture
def model_api():
    """The fake language model with no queued replies and no recorded calls."""
    MODEL.reset()
    yield MODEL
    MODEL.reset()


@pytest.fixture
def settings(monkeypatch):
    """The live Settings object; tests change fields through monkeypatch."""
    from researchos.config import get_settings

    class Patcher:
        def set(self, **values) -> None:
            for name, value in values.items():
                monkeypatch.setattr(get_settings(), name, value)

    return Patcher()


@pytest.fixture(autouse=True)
def clean_state():
    yield
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    with get_engine().begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    shutil.rmtree(STORAGE_ROOT, ignore_errors=True)


class Account:
    """A signed-in browser: a client with its own cookie jar."""

    def __init__(self, client: TestClient, user: dict, workspace_id: str) -> None:
        self.client = client
        self.user = user
        self.workspace_id = workspace_id

    def new_project(self, name: str = "Project") -> dict:
        response = self.client.post(
            f"/api/v1/workspaces/{self.workspace_id}/projects", json={"name": name}
        )
        assert response.status_code == 201, response.text
        return response.json()

    def upload(self, project_id: str, data: bytes, filename: str = "paper.pdf"):
        return self.client.post(
            f"/api/v1/projects/{project_id}/papers",
            params={"filename": filename},
            content=data,
            headers={"Content-Type": "application/pdf"},
        )


def sign_up() -> Account:
    client = TestClient(app, raise_server_exceptions=False)
    email = f"user-{uuid.uuid4().hex[:12]}@example.com"
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "correct horse battery", "display_name": "Tester"},
    )
    assert response.status_code == 201, response.text
    workspaces = client.get("/api/v1/workspaces").json()
    return Account(client, response.json(), workspaces[0]["id"])


@pytest.fixture
def owner() -> Account:
    return sign_up()


@pytest.fixture
def outsider() -> Account:
    return sign_up()


def add_member(owner: Account, role: str) -> Account:
    member = sign_up()
    response = owner.client.post(
        f"/api/v1/workspaces/{owner.workspace_id}/members",
        json={"email": member.user["email"], "role": role},
    )
    assert response.status_code == 201, response.text
    member.workspace_id = owner.workspace_id
    return member
