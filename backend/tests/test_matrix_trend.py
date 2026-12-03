"""MATRIX-03: deterministic trend timeline derived from papers and matrix cells."""

import uuid

from researchos.db import session_factory
from researchos.models import Paper
from researchos.worker import Worker
from tests.conftest import Account, add_member
from tests.pdf_samples import text_pdf


def upload(owner: Account, project_id: str):
    response = owner.upload(project_id, text_pdf(), "source.pdf")
    assert response.status_code == 202, response.text
    return response.json()


def patch_paper(owner: Account, project_id: str, paper_id: str, **values) -> dict:
    response = owner.client.patch(
        f"/api/v1/projects/{project_id}/papers/{paper_id}", json=values
    )
    assert response.status_code == 200, response.text
    return response.json()


def put_cell(owner: Account, project_id: str, paper_id: str, dimension: str, text: str, **extra):
    response = owner.client.put(
        f"/api/v1/projects/{project_id}/literature-matrix/{paper_id}/{dimension}",
        json={"text": text, "expected_version": 0, **extra},
    )
    assert response.status_code == 200, response.text
    return response.json()


def timeline(account: Account, project_id: str):
    return account.client.get(f"/api/v1/projects/{project_id}/literature-matrix/timeline")


def test_trend_buckets_labels_evidence_and_first_appearance(owner, outsider):
    project = owner.new_project()
    pid = project["id"]
    early = upload(owner, pid)
    late = upload(owner, pid)
    unknown = upload(owner, pid)
    # Jobs run oldest first; parsing gives the first paper a current evidence block.
    assert Worker().run_once()
    early_version = (
        f"/api/v1/projects/{pid}/papers/{early['id']}/"
        f"versions/{early['current_version']['id']}"
    )
    block = owner.client.get(f"{early_version}/blocks").json()["items"][0]
    patch_paper(owner, pid, early["id"], title="Alpha study", year=2020)
    patch_paper(owner, pid, late["id"], title="Beta study", year=2018)
    put_cell(owner, pid, late["id"], "method", "logistic regression")
    put_cell(owner, pid, late["id"], "dataset", "imagenet")
    put_cell(
        owner, pid, early["id"], "method", "  Logistic Regression  \nnot the label",
        block_id=block["id"],
    )
    put_cell(owner, pid, early["id"], "dataset", "ImageNet")
    put_cell(owner, pid, early["id"], "innovation", "x" * 250)
    # An unknown-year paper contributes a label but no first-appearance year.
    put_cell(owner, pid, unknown["id"], "method", "transformer")
    put_cell(owner, pid, unknown["id"], "dataset", "private corpus")

    assert outsider.client.get(
        f"/api/v1/projects/{pid}/literature-matrix/timeline"
    ).status_code == 404
    response = timeline(owner, pid)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    data = response.json()

    # Known years ascend; the unknown year is a separate bucket at the end.
    assert [bucket["year"] for bucket in data["buckets"]] == [2018, 2020, None]
    assert [bucket["count"] for bucket in data["buckets"]] == [1, 1, 1]
    assert data["empty_reason"] is None
    assert data["total_papers"] == 3 and data["included_papers"] == 3
    assert data["truncated"] is False

    by_year = {bucket["year"]: bucket for bucket in data["buckets"]}
    early_paper = by_year[2020]["papers"][0]
    assert early_paper["title"] == "Alpha study" and early_paper["year"] == 2020
    labels = {label["dimension"]: label for label in early_paper["labels"]}
    assert labels["method"]["text"] == "Logistic Regression"
    assert labels["method"]["source"]["block_id"] == block["id"]
    assert labels["method"]["source"]["status"] == "current"
    assert labels["method"]["source"]["page_no"] == block["page_no"]
    assert labels["dataset"]["text"] == "ImageNet"
    assert labels["innovation"]["truncated"] is True
    assert len(labels["innovation"]["text"]) == 200
    # Labels are fixed order: method, dataset, innovation.
    assert [label["dimension"] for label in early_paper["labels"]] == [
        "method", "dataset", "innovation",
    ]

    # Same text after trim + casefold appears once, at its earliest known year and form.
    methods = data["first_appearances"]["method"]
    datasets = data["first_appearances"]["dataset"]
    assert {"text": "logistic regression", "year": 2018} in methods
    assert sum(item["text"].casefold().strip() == "logistic regression" for item in methods) == 1
    assert {"text": "imagenet", "year": 2018} in datasets
    assert sum(item["text"].casefold().strip() == "imagenet" for item in datasets) == 1
    # Unknown-year papers are represented in their bucket but never invent a start year.
    assert all(item["text"] != "transformer" for item in methods)
    assert all(item["text"] != "private corpus" for item in datasets)
    unknown_paper = by_year[None]["papers"][0]
    assert unknown_paper["year"] is None
    assert {label["dimension"]: label["text"] for label in unknown_paper["labels"]} == {
        "method": "transformer",
        "dataset": "private corpus",
    }


def test_trend_empty_noyears_viewer_and_archived_are_readable(owner, outsider):
    project = owner.new_project()
    pid = project["id"]
    viewer = add_member(owner, "viewer")

    empty = timeline(owner, pid).json()
    assert empty["buckets"] == [] and empty["first_appearances"] == {"method": [], "dataset": []}
    assert empty["empty_reason"] == "no_papers"
    assert empty["total_papers"] == 0 and empty["truncated"] is False

    # Viewer can read, outsider gets the same 404 as a missing project.
    viewer_read = viewer.client.get(f"/api/v1/projects/{pid}/literature-matrix/timeline")
    assert viewer_read.status_code == 200
    assert outsider.client.get(
        f"/api/v1/projects/{pid}/literature-matrix/timeline"
    ).status_code == 404

    paper, _ = upload(owner, pid)
    no_years = timeline(viewer, pid)
    assert no_years.status_code == 200
    body = no_years.json()
    assert body["empty_reason"] == "no_years"
    assert [bucket["year"] for bucket in body["buckets"]] == [None]
    assert body["buckets"][0]["count"] == 1
    assert body["buckets"][0]["papers"][0]["paper_id"] == paper["id"]
    assert body["buckets"][0]["papers"][0]["labels"] == []

    response = owner.client.patch(
        f"/api/v1/projects/{pid}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert response.status_code == 200, response.text
    archived = timeline(owner, pid)
    assert archived.status_code == 200 and archived.headers["cache-control"] == "private, no-store"
    assert archived.json()["total_papers"] == 1


def test_trend_truncates_at_300_and_reports_total(owner):
    project = owner.new_project()
    pid = uuid.UUID(project["id"])
    with session_factory()() as db:
        for index in range(302):
            db.add(
                Paper(
                    workspace_id=uuid.UUID(project["workspace_id"]),
                    project_id=pid,
                    created_by=uuid.UUID(owner.user["id"]),
                    title=f"Paper {index:03d}",
                    authors=[],
                    year=2000 + (index % 5),
                    venue=f"Venue {index % 3}",
                    metadata_provenance={},
                )
            )
        db.commit()

    response = timeline(owner, project["id"])
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["total_papers"] == 302
    assert data["included_papers"] == 300 and data["limit"] == 300
    assert data["truncated"] is True
    assert sum(bucket["count"] for bucket in data["buckets"]) == 300
    # Seeded papers have no matrix cells: buckets exist, labels and aggregates are empty.
    assert all(not paper["labels"] for bucket in data["buckets"] for paper in bucket["papers"])
    assert data["first_appearances"] == {"method": [], "dataset": []}
    assert {bucket["year"] for bucket in data["buckets"]} == {2000, 2001, 2002, 2003, 2004}
