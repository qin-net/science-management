"""MATRIX-02: project-defined matrix dimensions and their evidence-linked cells."""

import uuid

from sqlalchemy import func, or_, select

from researchos.db import get_engine
from researchos.models import LiteratureMatrixCell
from researchos.worker import Worker
from tests.conftest import add_member
from tests.pdf_samples import text_pdf


def upload(owner, pid):
    response = owner.upload(pid, text_pdf(), "source.pdf")
    assert response.status_code == 202
    paper = response.json()
    doc = f"/api/v1/projects/{pid}/papers/{paper['id']}"
    version = f"{doc}/versions/{paper['current_version']['id']}"
    assert Worker().run_once()
    block = owner.client.get(f"{version}/blocks").json()["items"][0]
    return paper, doc, version, block


def create(account, project_id: str, name: str) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/matrix-dimensions", json={"name": name}
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_names_are_trimmed_case_insensitively_unique_and_bounded(owner):
    pid = owner.new_project()["id"]
    root = f"/api/v1/projects/{pid}/matrix-dimensions"

    first = owner.client.post(root, json={"name": "  Novelty  "})
    assert first.status_code == 201, first.text
    item = first.json()
    assert item["name"] == "Novelty"
    assert item["position"] == 0 and item["version"] == 1

    duplicate = owner.client.post(root, json={"name": "novelty"})
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "matrix_dimension_exists"

    for bad in ("", "   ", "x" * 41, "bad\x00name"):
        assert owner.client.post(root, json={"name": bad}).status_code == 422

    second = create(owner, pid, "Impact")
    assert second["position"] == 1
    names = [row["name"] for row in owner.client.get(root).json()["items"]]
    assert names == ["Novelty", "Impact"]


def test_rename_is_versioned_and_also_unique(owner):
    pid = owner.new_project()["id"]
    root = f"/api/v1/projects/{pid}/matrix-dimensions"
    first = create(owner, pid, "Novelty")
    create(owner, pid, "Impact")

    renamed = owner.client.patch(
        f"{root}/{first['id']}", json={"name": "  Freshness  ", "expected_version": 1}
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Freshness"
    assert renamed.json()["version"] == 2

    same = owner.client.patch(
        f"{root}/{first['id']}", json={"name": "Freshness", "expected_version": 2}
    )
    assert same.status_code == 200 and same.json()["version"] == 2

    stale = owner.client.patch(
        f"{root}/{first['id']}", json={"name": "Again", "expected_version": 1}
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "version_conflict"
    assert stale.json()["error"]["details"]["current_version"] == 2

    duplicate = owner.client.patch(
        f"{root}/{first['id']}", json={"name": "impact", "expected_version": 2}
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "matrix_dimension_exists"


def test_permissions_and_outsider_visibility(owner, outsider):
    pid = owner.new_project()["id"]
    root = f"/api/v1/projects/{pid}/matrix-dimensions"
    viewer = add_member(owner, "viewer")
    created = create(owner, pid, "Novelty")
    path = f"{root}/{created['id']}"

    assert outsider.client.get(root).status_code == 404
    assert outsider.client.post(root, json={"name": "Outsider"}).status_code == 404
    assert outsider.client.patch(path, json={"name": "X", "expected_version": 1}).status_code == 404
    assert outsider.client.delete(path).status_code == 404

    assert viewer.client.get(root).status_code == 200
    assert viewer.client.post(root, json={"name": "Viewer"}).status_code == 403
    assert viewer.client.patch(path, json={"name": "X", "expected_version": 1}).status_code == 403
    assert viewer.client.put(
        f"{root}/order", json={"ordered_ids": [created["id"]]}
    ).status_code == 403
    assert viewer.client.delete(path).status_code == 403


def test_reorder_requires_the_complete_current_set(owner):
    pid = owner.new_project()["id"]
    root = f"/api/v1/projects/{pid}/matrix-dimensions"
    first = create(owner, pid, "First")
    second = create(owner, pid, "Second")
    third = create(owner, pid, "Third")

    reordered = owner.client.put(
        f"{root}/order",
        json={"ordered_ids": [third["id"], first["id"], second["id"]]},
    )
    assert reordered.status_code == 200, reordered.text
    items = reordered.json()["items"]
    assert [item["name"] for item in items] == ["Third", "First", "Second"]
    assert [item["position"] for item in items] == [0, 1, 2]

    missing = owner.client.put(
        f"{root}/order", json={"ordered_ids": [third["id"], first["id"]]}
    )
    assert missing.status_code == 409
    assert missing.json()["error"]["code"] == "version_conflict"

    repeated = owner.client.put(
        f"{root}/order",
        json={"ordered_ids": [first["id"], first["id"], second["id"], third["id"]]},
    )
    assert repeated.status_code == 422
    assert repeated.json()["error"]["code"] == "invalid_dimension_order"

    unchanged = owner.client.get(root).json()["items"]
    assert [item["name"] for item in unchanged] == ["Third", "First", "Second"]


def test_delete_removes_values_and_re_numbers_positions(owner):
    pid = owner.new_project()["id"]
    paper, _, _, block = upload(owner, pid)
    root = f"/api/v1/projects/{pid}/matrix-dimensions"
    first = create(owner, pid, "First")
    target = create(owner, pid, "Target")
    last = create(owner, pid, "Last")

    cell_url = (
        f"/api/v1/projects/{pid}/literature-matrix/{paper['id']}/custom/{target['id']}"
    )
    assert (
        owner.client.put(
            cell_url,
            json={"text": "Compared baselines.", "block_id": block["id"], "expected_version": 0},
        ).status_code
        == 200
    )

    deleted = owner.client.delete(f"{root}/{target['id']}")
    assert deleted.status_code == 204
    items = owner.client.get(root).json()["items"]
    assert [item["name"] for item in items] == ["First", "Last"]
    assert [item["position"] for item in items] == [0, 1]

    matrix = owner.client.get(f"/api/v1/projects/{pid}/literature-matrix").json()
    key = f"custom:{target['id']}"
    assert all(
        cell["dimension"] != key for row in matrix["rows"] for cell in row["cells"]
    )
    assert [item["id"] for item in matrix["dimensions"]] == [
        first["id"],
        last["id"],
    ]

    with get_engine().connect() as connection:
        orphans = connection.execute(
            select(func.count())
            .select_from(LiteratureMatrixCell)
            .where(
                or_(
                    LiteratureMatrixCell.dimension == key,
                    LiteratureMatrixCell.dimension_id == uuid.UUID(target["id"]),
                )
            )
        ).scalar_one()
    assert orphans == 0

    assert owner.client.delete(f"{root}/{target['id']}").status_code == 404


def test_custom_cell_reuses_evidence_and_optimistic_versioning(owner, outsider):
    pid = owner.new_project()["id"]
    paper, _, _, block = upload(owner, pid)
    dimension = create(owner, pid, "Novelty")
    root = f"/api/v1/projects/{pid}/literature-matrix"
    cell = f"{root}/{paper['id']}/custom/{dimension['id']}"
    request = {
        "text": "Compares the baselines.",
        "block_id": block["id"],
        "expected_version": 0,
    }

    assert outsider.client.put(cell, json=request).status_code == 404

    result = owner.client.put(cell, json=request)
    assert result.status_code == 200, result.text
    saved = result.json()
    assert saved["dimension"] == f"custom:{dimension['id']}"
    assert saved["version"] == 1
    assert saved["source"]["status"] == "current"
    assert saved["source"]["page_no"] == block["page_no"]
    assert saved["source"]["content_hash"] == block["content_hash"]

    page = owner.client.get(root).json()
    assert [item["id"] for item in page["dimensions"]] == [dimension["id"]]
    row = next(item for item in page["rows"] if item["paper_id"] == paper["id"])
    assert next(
        item for item in row["cells"] if item["dimension"] == saved["dimension"]
    ) == saved

    assert owner.client.put(cell, json={**request, "text": "Overwrite"}).status_code == 409

    cleared = owner.client.put(cell, json={"text": "", "expected_version": 1})
    assert cleared.status_code == 200
    assert cleared.json() == {
        "dimension": f"custom:{dimension['id']}",
        "version": 2,
        "text": "",
        "source": None,
    }

    unknown = f"{root}/{paper['id']}/custom/{uuid.uuid4()}"
    assert (
        owner.client.put(unknown, json={"text": "x", "expected_version": 0}).status_code
        == 404
    )
    other_pid = owner.new_project("Other")["id"]
    other = create(owner, other_pid, "Elsewhere")
    assert (
        owner.client.put(
            f"{root}/{paper['id']}/custom/{other['id']}",
            json={"text": "x", "expected_version": 0},
        ).status_code
        == 404
    )


def test_archived_project_keeps_custom_dimensions_read_only(owner):
    pid = owner.new_project()["id"]
    paper, _, _, _ = upload(owner, pid)
    dimension = create(owner, pid, "Novelty")
    project_path = f"/api/v1/projects/{pid}"
    assert (
        owner.client.patch(
            project_path, json={"expected_version": 1, "status": "archived"}
        ).status_code
        == 200
    )
    root = f"{project_path}/matrix-dimensions"
    cell = f"{project_path}/literature-matrix/{paper['id']}/custom/{dimension['id']}"

    assert owner.client.get(root).status_code == 200
    matrix = owner.client.get(f"{project_path}/literature-matrix")
    assert matrix.status_code == 200
    assert [item["id"] for item in matrix.json()["dimensions"]] == [dimension["id"]]

    for response in (
        owner.client.post(root, json={"name": "Another"}),
        owner.client.patch(
            f"{root}/{dimension['id']}", json={"name": "Renamed", "expected_version": 1}
        ),
        owner.client.put(f"{root}/order", json={"ordered_ids": [dimension["id"]]}),
        owner.client.delete(f"{root}/{dimension['id']}"),
        owner.client.put(cell, json={"text": "x", "expected_version": 0}),
    ):
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "project_archived"
