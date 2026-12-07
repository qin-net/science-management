"""Real RAGFlow HTTP client, project sync and source-mapped retrieval (BRAIN-08/READ-21)."""

from pydantic import SecretStr

from researchos import ragflow
from researchos.config import get_settings
from tests.conftest import add_member
from tests.fake_services import FakeRagflow, RunningApp
from tests.test_ask import parsed_paper


def _configure(settings, base_url: str, key: str = "ragflow-key") -> None:
    settings.set(
        ragflow_enabled=True,
        ragflow_base_url=base_url,
        ragflow_api_key=SecretStr(key),
        ragflow_dataset_prefix="researchos",
        ragflow_max_documents_per_sync=100,
        ragflow_top_k=8,
        ragflow_similarity_threshold=0.2,
        ragflow_vector_similarity_weight=0.3,
        ragflow_timeout_seconds=5.0,
    )


def _prefix(pid: str) -> str:
    return f"/api/v1/projects/{pid}/knowledge/ragflow"


def test_ragflow_syncs_blocks_parses_and_maps_retrieval_to_block_ids(owner, settings):
    fake = FakeRagflow()
    with RunningApp(fake.app) as server:
        _configure(settings, server.url)
        project = owner.new_project()
        pid = project["id"]
        viewer = add_member(owner, "viewer")
        paper_id, blocks = parsed_paper(owner, pid, "The Orion trial achieved 71 percent.")

        synced = owner.client.post(f"{_prefix(pid)}/sync")
        assert synced.status_code == 200, synced.text
        result = synced.json()
        assert result["uploaded"] == len(fake.uploads)
        assert result["uploaded"] > 0
        assert result["failed"] == 0 and result["truncated"] is False
        assert fake.datasets[0]["name"] == f"researchos-{pid}"
        assert len(fake.parses) == result["uploaded"]
        assert all(parse for parse in fake.parses)
        upload = fake.uploads[0]["body"]
        assert b"[researchos paper=" in upload
        assert b"block=" in upload
        assert fake.uploads[0]["content_type"].startswith("multipart/form-data")

        document_id = fake.documents[-1]["id"]
        fake.chunks = [
            {
                "content": "The Orion trial achieved 71 percent.",
                "document_id": document_id,
                "similarity": 0.93,
            }
        ]
        queried = viewer.client.post(
            f"{_prefix(pid)}/query", json={"question": "What did Orion achieve?"}
        )
        assert queried.status_code == 200, queried.text
        payload = queried.json()
        assert payload["synced"] is True
        assert payload["dropped"] == 0
        assert len(payload["hits"]) == 1
        hit = payload["hits"][0]
        assert hit["paper_id"] == paper_id
        assert hit["paper_version_id"] is not None and hit["paper_version_id"] != paper_id
        assert hit["block_id"] in {block["id"] for block in blocks}
        assert hit["page_no"] >= 1
        assert hit["similarity"] == 0.93
        assert fake.retrievals[0]["question"] == "What did Orion achieve?"
        assert fake.retrievals[0]["dataset_ids"] == ["ds-1"]
        assert fake.retrievals[0]["top_k"] == 8
        assert fake.retrievals[0]["similarity_threshold"] == 0.2
        assert fake.retrievals[0]["vector_similarity_weight"] == 0.3

        again = owner.client.post(f"{_prefix(pid)}/sync")
        assert again.status_code == 200
        assert again.json()["uploaded"] == 0
        assert again.json()["skipped"] == result["uploaded"]
        assert len(fake.uploads) == result["uploaded"]

        fake.chunks = [{"content": "other", "document_id": "not-ours", "similarity": 0.4}]
        unmapped = viewer.client.post(
            f"{_prefix(pid)}/query", json={"question": "unknown"}
        )
        assert unmapped.json()["hits"] == [] and unmapped.json()["dropped"] == 1


def test_ragflow_permissions_paper_filter_and_archived_write(owner, outsider, settings):
    fake = FakeRagflow()
    with RunningApp(fake.app) as server:
        _configure(settings, server.url)
        project = owner.new_project()
        other = owner.new_project()
        pid = project["id"]
        viewer = add_member(owner, "viewer")
        paper_id, _ = parsed_paper(owner, pid, "Filtered fact about Orion.")
        other_paper, _ = parsed_paper(owner, other["id"], "Other project fact.")

        assert viewer.client.post(f"{_prefix(pid)}/sync").status_code == 403
        assert outsider.client.post(f"{_prefix(pid)}/sync").status_code == 404
        assert outsider.client.post(
            f"{_prefix(pid)}/query", json={"question": "x"}
        ).status_code == 404
        filtered = owner.client.post(
            f"{_prefix(pid)}/sync", json={"paper_ids": [paper_id]}
        )
        assert filtered.status_code == 200, filtered.text
        assert owner.client.post(
            f"{_prefix(pid)}/sync", json={"paper_ids": [other_paper]}
        ).status_code == 404

        fake.chunks = [
            {
                "content": "Filtered fact about Orion.",
                "document_id": fake.documents[-1]["id"],
                "similarity": 0.8,
            }
        ]
        query = viewer.client.post(
            f"{_prefix(pid)}/query",
            json={"question": "Orion", "paper_ids": [paper_id], "limit": 3},
        )
        assert query.status_code == 200
        assert query.json()["hits"][0]["paper_id"] == paper_id
        assert fake.retrievals[0]["top_k"] == 3
        assert set(fake.retrievals[0]["document_ids"]) == {
            document["id"] for document in fake.documents
        }

        archived = owner.client.patch(
            f"/api/v1/projects/{pid}",
            json={"status": "archived", "expected_version": project["version"]},
        )
        assert archived.status_code == 200
        assert owner.client.post(f"{_prefix(pid)}/sync").status_code == 409
        assert viewer.client.post(
            f"{_prefix(pid)}/query", json={"question": "Orion"}
        ).status_code == 200


def test_ragflow_query_defaults_to_configured_top_k_and_clamps_limit(owner, settings):
    fake = FakeRagflow()
    with RunningApp(fake.app) as server:
        _configure(settings, server.url)
        settings.set(ragflow_top_k=4)
        project = owner.new_project()
        pid = project["id"]
        parsed_paper(owner, pid, "The Orion trial achieved 71 percent.")
        synced = owner.client.post(f"{_prefix(pid)}/sync")
        assert synced.status_code == 200, synced.text
        fake.chunks = [
            {
                "content": "The Orion trial achieved 71 percent.",
                "document_id": fake.documents[-1]["id"],
                "similarity": 0.9,
            }
        ]

        default = owner.client.post(f"{_prefix(pid)}/query", json={"question": "default"})
        assert default.status_code == 200, default.text
        assert fake.retrievals[-1]["top_k"] == 4

        below = owner.client.post(
            f"{_prefix(pid)}/query", json={"question": "below", "limit": 2}
        )
        assert below.status_code == 200, below.text
        assert fake.retrievals[-1]["top_k"] == 2

        above = owner.client.post(
            f"{_prefix(pid)}/query", json={"question": "above", "limit": 64}
        )
        assert above.status_code == 200, above.text
        assert fake.retrievals[-1]["top_k"] == 4


def test_ragflow_unconfigured_is_explicit_503(owner, settings):
    settings.set(ragflow_enabled=False, ragflow_base_url="", ragflow_api_key=SecretStr(""))
    assert ragflow.client(get_settings()) is None
    project = owner.new_project()
    pid = project["id"]
    sync = owner.client.post(f"{_prefix(pid)}/sync")
    assert sync.status_code == 503
    assert sync.json()["error"]["code"] == "ragflow_unavailable"
    query = owner.client.post(f"{_prefix(pid)}/query", json={"question": "x"})
    assert query.status_code == 503


def test_ragflow_auth_failure_is_explicit(owner, settings):
    fake = FakeRagflow(api_key="right-key")
    with RunningApp(fake.app) as server:
        _configure(settings, server.url, key="wrong-key")
        project = owner.new_project()
        pid = project["id"]
        response = owner.client.post(f"{_prefix(pid)}/sync")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "ragflow_auth_failed"
