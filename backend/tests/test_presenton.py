"""Real Presenton HTTP client, polling, auth and private PPTX storage (MEET-03/AUDIT-04)."""

from pydantic import SecretStr

from researchos import presenton
from researchos.config import get_settings
from tests.conftest import add_member
from tests.fake_services import FakePresenton, RunningApp


def _configure(settings, base_url: str, key: str = "presenton-key") -> None:
    settings.set(
        presenton_base_url=base_url,
        presenton_api_key=SecretStr(key),
        presenton_generate_path="/api/v1/presentation/generate",
        presenton_status_path="/api/v1/presentation/{presentation_id}",
        presenton_download_path="/api/v1/presentation/{presentation_id}/download",
        presenton_poll_seconds=0.05,
        presenton_max_wait_seconds=10.0,
        presenton_max_retries=3,
        presenton_timeout_seconds=5.0,
        presenton_language="Chinese",
        presenton_template="general",
    )


def test_presenton_client_sends_shape_retries_polls_and_downloads(settings):
    fake = FakePresenton()
    with RunningApp(fake.app) as server:
        _configure(settings, server.url)
        client = presenton.client(get_settings())
        assert client is not None
        with client:
            presentation_id, data = client.generate_and_wait(
                "# Weekly\n\n## Results\n\n真实进展",
                n_slides=2,
                language="Chinese",
                template="academic",
                poll_seconds=0.05,
                max_wait_seconds=10.0,
                max_retries=3,
            )
    assert presentation_id == "pres-1"
    assert data.startswith(b"PK\x03\x04")
    assert fake.polls == 3  # one retryable 503, one processing, one completed
    assert fake.downloads == 1
    assert fake.requests == [
        {
            "content": "# Weekly\n\n## Results\n\n真实进展",
            "n_slides": 2,
            "language": "Chinese",
            "template": "academic",
            "export_as": "pptx",
        }
    ]


def test_presenton_generate_stores_private_pptx_and_serves_it_to_readers(owner, outsider, settings):
    fake = FakePresenton()
    with RunningApp(fake.app) as server:
        _configure(settings, server.url)
        project = owner.new_project()
        pid = project["id"]
        viewer = add_member(owner, "viewer")
        generated = owner.client.post(
            f"/api/v1/projects/{pid}/presentations/generate",
            json={
                "title": "组会",
                "slides": [
                    {"title": "进展", "body": "完成了真实集成"},
                    {"title": "下一步", "body": "跑通测试"},
                ],
                "template": "academic",
                "language": "Chinese",
            },
        )
        assert generated.status_code == 201, generated.text
        item = generated.json()
        assert item["provider"] == "presenton"
        assert item["template"] == "academic"
        assert item["slide_count"] == 1
        assert item["size_bytes"] == len(fake.pptx)
        assert len(item["sha256"]) == 64
        assert generated.headers["cache-control"] == "private, no-store"

        listing = viewer.client.get(f"/api/v1/projects/{pid}/presentations")
        assert listing.status_code == 200
        assert [row["id"] for row in listing.json()] == [item["id"]]
        fetched = viewer.client.get(item["download_path"])
        assert fetched.status_code == 200
        assert fetched.content == fake.pptx
        assert fetched.headers["content-disposition"].startswith("attachment;")
        assert outsider.client.get(item["download_path"]).status_code == 404

        assert fake.requests[0]["n_slides"] == 2
        assert "## 进展" in fake.requests[0]["content"]
        assert "完成了真实集成" in fake.requests[0]["content"]

        # EXTRA-04 counts the generated deck as a meeting.pptx activity record.
        dna = owner.client.get(f"/api/v1/projects/{pid}/research-dna")
        assert dna.status_code == 200, dna.text
        expression = next(
            item for item in dna.json()["dimensions"] if item["key"] == "expression"
        )
        pptx = next(
            entry for entry in expression["evidence"] if entry["key"] == "meeting_pptx"
        )
        assert pptx["count"] == 1 and pptx["ids"] == [item["id"]]

        archived = owner.client.patch(
            f"/api/v1/projects/{pid}",
            json={"status": "archived", "expected_version": project["version"]},
        )
        assert archived.status_code == 200
        assert owner.client.post(
            f"/api/v1/projects/{pid}/presentations/generate",
            json={"slides": [{"title": "x", "body": "y"}]},
        ).status_code == 409


def test_presenton_unconfigured_is_explicit_503(owner, settings):
    settings.set(presenton_base_url="", presenton_api_key=SecretStr(""))
    assert presenton.client(get_settings()) is None
    project = owner.new_project()
    response = owner.client.post(
        f"/api/v1/projects/{project['id']}/presentations/generate",
        json={"slides": [{"title": "x", "body": "y"}]},
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "presenton_unavailable"


def test_presenton_failed_generation_is_not_stored(owner, settings):
    fake = FakePresenton()
    fake.status_sequence = [{"status": "failed", "error": "model error"}]
    with RunningApp(fake.app) as server:
        _configure(settings, server.url)
        project = owner.new_project()
        pid = project["id"]
        response = owner.client.post(
            f"/api/v1/projects/{pid}/presentations/generate",
            json={"slides": [{"title": "x", "body": "y"}]},
        )
        assert response.status_code == 502
        assert response.json()["error"]["code"] == "presenton_generation_failed"
        assert owner.client.get(f"/api/v1/projects/{pid}/presentations").json() == []


def test_presenton_rejects_non_pptx_download(owner, settings):
    fake = FakePresenton()
    fake.pptx = b"not a zip"
    fake.status_sequence = [{"status": "completed"}]
    with RunningApp(fake.app) as server:
        _configure(settings, server.url)
        project = owner.new_project()
        pid = project["id"]
        response = owner.client.post(
            f"/api/v1/projects/{pid}/presentations/generate",
            json={"slides": [{"title": "x", "body": "y"}]},
        )
        assert response.status_code == 502
        assert response.json()["error"]["code"] == "presenton_invalid_pptx"
        assert fake.downloads == 1


def test_presenton_bad_api_key_is_reported(settings):
    fake = FakePresenton(api_key="right-key")
    with RunningApp(fake.app) as server:
        _configure(settings, server.url, key="wrong-key")
        client = presenton.client(get_settings())
        assert client is not None
        try:
            with client:
                client.generate_and_wait(
                    "x",
                    n_slides=1,
                    language="Chinese",
                    template="general",
                    poll_seconds=0.05,
                    max_wait_seconds=2.0,
                    max_retries=0,
                )
        except presenton.PresentonError as error:
            assert error.code == "presenton_auth_failed"
        else:  # pragma: no cover - defensive
            raise AssertionError("bad API key was accepted")
