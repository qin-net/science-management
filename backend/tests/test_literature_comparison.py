"""READ-18: multi-paper comparison assembled only from stored matrix cells.

No model is involved. The scenarios cover values and evidence, explicit 未提取, condition
incompatibility, deterministic order, validation, permissions, archive readability and the
absence of writes or invented values.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from researchos.db import session_factory
from researchos.models import LiteratureMatrixCell, ModelCall
from researchos.worker import Worker
from tests.conftest import Account, add_member
from tests.pdf_samples import text_pdf

ROOT = "/api/v1/projects/{pid}/literature-comparison"


def make_paper(owner: Account, pid: str) -> tuple[dict, dict, str]:
    """Upload and parse one paper; return it, its first block and its version URL."""
    response = owner.upload(pid, text_pdf(), "source.pdf")
    assert response.status_code == 202, response.text
    paper = response.json()
    assert Worker().run_once()
    version = (
        f"/api/v1/projects/{pid}/papers/{paper['id']}/"
        f"versions/{paper['current_version']['id']}"
    )
    blocks = owner.client.get(f"{version}/blocks").json()["items"]
    assert blocks
    return paper, blocks[0], version


def put_cell(
    account: Account,
    pid: str,
    paper_id: str,
    dimension: str,
    text: str,
    block: dict | None = None,
) -> dict:
    payload: dict = {"text": text, "expected_version": 0}
    if block is not None:
        payload["block_id"] = block["id"]
    response = account.client.put(
        f"/api/v1/projects/{pid}/literature-matrix/{paper_id}/{dimension}",
        json=payload,
    )
    assert response.status_code == 200, response.text
    return response.json()


def put_custom_cell(
    account: Account,
    pid: str,
    paper_id: str,
    dimension_id: str,
    text: str,
    block: dict | None = None,
) -> dict:
    payload: dict = {"text": text, "expected_version": 0}
    if block is not None:
        payload["block_id"] = block["id"]
    response = account.client.put(
        f"/api/v1/projects/{pid}/literature-matrix/{paper_id}/custom/{dimension_id}",
        json=payload,
    )
    assert response.status_code == 200, response.text
    return response.json()


def create_dimension(account: Account, pid: str, name: str) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{pid}/matrix-dimensions", json={"name": name}
    )
    assert response.status_code == 201, response.text
    return response.json()


def comparison(
    account: Account,
    pid: str,
    paper_ids: list[str],
    dimensions: list[str] | None = None,
):
    params: list[tuple[str, str]] = [("paper_ids", ident) for ident in paper_ids]
    for dimension in dimensions or []:
        params.append(("dimensions", dimension))
    return account.client.get(ROOT.format(pid=pid), params=params)


def by_key(data: dict) -> dict[str, dict]:
    return {dimension["key"]: dimension for dimension in data["dimensions"]}


def test_c1_c2_c8_values_evidence_missing_dimension_and_determinism(owner: Account):
    pid = owner.new_project()["id"]
    alpha, alpha_block, _ = make_paper(owner, pid)
    beta, _, _ = make_paper(owner, pid)
    owner.client.patch(
        f"/api/v1/projects/{pid}/papers/{alpha['id']}", json={"title": "Alpha study"}
    )
    owner.client.patch(
        f"/api/v1/projects/{pid}/papers/{beta['id']}", json={"title": "Beta study"}
    )
    put_cell(owner, pid, alpha["id"], "method", "Logistic regression", alpha_block)
    put_cell(owner, pid, beta["id"], "method", "Transformer")
    put_cell(owner, pid, alpha["id"], "dataset", "ImageNet")
    put_cell(owner, pid, beta["id"], "dataset", "ImageNet")

    with session_factory()() as db:
        versions_before = list(
            db.scalars(
                select(LiteratureMatrixCell.version).order_by(
                    LiteratureMatrixCell.paper_id, LiteratureMatrixCell.dimension
                )
            )
        )
        calls_before = db.scalar(select(ModelCall.id).limit(1))

    response = comparison(owner, pid, [alpha["id"], beta["id"]])
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    data = response.json()

    # The five fixed dimensions are always present, in 021's order.
    assert [item["key"] for item in data["dimensions"]] == [
        "question",
        "method",
        "dataset",
        "innovation",
        "limitations",
    ]
    assert data["state"] == "partial"
    assert data["paper_count"] == 2
    assert data["ranking"] == "none"
    assert datetime.fromisoformat(data["generated_at"]).utcoffset() == timedelta(0)

    alpha_cell = next(
        cell for cell in by_key(data)["method"]["cells"] if cell["paper_id"] == alpha["id"]
    )
    assert alpha_cell["text"] == "Logistic regression"
    assert alpha_cell["missing"] is False
    assert alpha_cell["source"]["block_id"] == alpha_block["id"]
    assert alpha_cell["source"]["page_no"] == alpha_block["page_no"]
    assert alpha_cell["source"]["status"] == "current"

    beta_cell = next(
        cell for cell in by_key(data)["method"]["cells"] if cell["paper_id"] == beta["id"]
    )
    assert beta_cell["text"] == "Transformer" and beta_cell["source"] is None

    # A dimension neither paper filled is explicit, not invented.
    innovation = by_key(data)["innovation"]
    assert innovation["missing_count"] == 2
    assert all(cell["missing"] and cell["text"] is None for cell in innovation["cells"])
    assert innovation["comparability"]["status"] == "needs_manual_review"

    # Same paper set in a different request order yields the same columns and verdicts.
    reversed_response = comparison(owner, pid, [beta["id"], alpha["id"]])
    assert reversed_response.status_code == 200
    assert reversed_response.json()["papers"] == data["papers"]
    assert [item["key"] for item in reversed_response.json()["dimensions"]] == [
        item["key"] for item in data["dimensions"]
    ]
    assert reversed_response.json()["dimensions"] == data["dimensions"]

    with session_factory()() as db:
        assert list(
            db.scalars(
                select(LiteratureMatrixCell.version).order_by(
                    LiteratureMatrixCell.paper_id, LiteratureMatrixCell.dimension
                )
            )
        ) == versions_before
        assert db.scalar(select(ModelCall.id).limit(1)) == calls_before


def test_c3_differing_conditions_are_not_comparable_and_are_never_ranked(owner: Account):
    pid = owner.new_project()["id"]
    alpha, _, _ = make_paper(owner, pid)
    beta, _, _ = make_paper(owner, pid)
    put_cell(owner, pid, alpha["id"], "method", "Logistic regression")
    put_cell(owner, pid, beta["id"], "method", "Transformer")
    put_cell(owner, pid, alpha["id"], "dataset", "ImageNet")
    put_cell(owner, pid, beta["id"], "dataset", "CIFAR-10")

    response = comparison(owner, pid, [alpha["id"], beta["id"]])
    assert response.status_code == 200, response.text
    data = response.json()
    dimensions = by_key(data)

    assert dimensions["dataset"]["is_condition"] is True
    assert dimensions["dataset"]["comparability"]["status"] == "not_comparable"
    assert dimensions["method"]["comparability"]["status"] == "not_comparable"
    assert "数据集" in dimensions["method"]["comparability"]["reason"]

    condition = next(item for item in data["conditions"] if item["kind"] == "dataset")
    assert condition["status"] == "not_comparable"
    assert {cell["text"] for cell in condition["cells"]} == {"ImageNet", "CIFAR-10"}

    differences = dimensions["method"]["comparability"]["differences"]
    assert {cell["text"] for cell in differences} == {"ImageNet", "CIFAR-10"}

    # No ranking, score or aggregate is produced anywhere.
    assert data["ranking"] == "none"
    serialized = response.text
    for forbidden in ('"score"', '"rank"', '"better"', '"aggregate"'):
        assert forbidden not in serialized


def test_c4_matching_conditions_compare_and_missing_conditions_need_review(owner: Account):
    pid = owner.new_project()["id"]
    alpha, _, _ = make_paper(owner, pid)
    beta, _, _ = make_paper(owner, pid)
    put_cell(owner, pid, alpha["id"], "method", "Logistic regression")
    put_cell(owner, pid, beta["id"], "method", "Transformer")
    # Recorded equality ignores case and repeated whitespace only.
    put_cell(owner, pid, alpha["id"], "dataset", "ImageNet  1K")
    put_cell(owner, pid, beta["id"], "dataset", "imagenet 1k")

    data = comparison(owner, pid, [alpha["id"], beta["id"]]).json()
    dimensions = by_key(data)
    assert dimensions["dataset"]["comparability"]["status"] == "comparable"
    assert dimensions["method"]["comparability"]["status"] == "comparable"
    assert dimensions["method"]["comparability"]["status_label"] == "可比"

    # One paper missing the condition is a manual-review case, never "comparable".
    gamma, _, _ = make_paper(owner, pid)
    put_cell(owner, pid, gamma["id"], "method", "Random forest")
    data = comparison(owner, pid, [alpha["id"], gamma["id"]]).json()
    dimensions = by_key(data)
    assert dimensions["dataset"]["comparability"]["status"] == "needs_manual_review"
    assert dimensions["method"]["comparability"]["status"] == "needs_manual_review"
    assert "未记录" in dimensions["dataset"]["comparability"]["reason"]

    # When nobody recorded any dataset, the comparison says so instead of guessing.
    delta, _, _ = make_paper(owner, pid)
    epsilon, _, _ = make_paper(owner, pid)
    put_cell(owner, pid, delta["id"], "method", "A")
    put_cell(owner, pid, epsilon["id"], "method", "B")
    data = comparison(owner, pid, [delta["id"], epsilon["id"]]).json()
    assert by_key(data)["method"]["comparability"]["status"] == "needs_manual_review"
    assert "没有记录数据集" in by_key(data)["dataset"]["comparability"]["reason"]


def test_c5_paper_selection_validation(owner: Account):
    pid = owner.new_project()["id"]
    alpha, _, _ = make_paper(owner, pid)
    beta, _, _ = make_paper(owner, pid)
    other_pid = owner.new_project()["id"]
    cross, _, _ = make_paper(owner, other_pid)

    too_few = comparison(owner, pid, [alpha["id"]])
    assert too_few.status_code == 422
    assert too_few.json()["error"]["code"] == "invalid_comparison_papers"

    too_many = comparison(owner, pid, [str(uuid.uuid4()) for _ in range(6)])
    assert too_many.status_code == 422
    assert too_many.json()["error"]["code"] == "invalid_comparison_papers"

    duplicate = comparison(owner, pid, [alpha["id"], alpha["id"]])
    assert duplicate.status_code == 422
    assert duplicate.json()["error"]["code"] == "duplicate_comparison_papers"

    unknown = comparison(owner, pid, [alpha["id"], str(uuid.uuid4())])
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "not_found"

    # A paper in another project is indistinguishable from an unknown one.
    foreign = comparison(owner, pid, [alpha["id"], cross["id"]])
    assert foreign.status_code == 404
    assert foreign.json()["error"]["code"] == "not_found"

    # Still valid with exactly two project papers.
    assert comparison(owner, pid, [alpha["id"], beta["id"]]).status_code == 200


def test_c6_dimensions_are_validated_and_custom_conditions_detected(owner: Account):
    pid = owner.new_project()["id"]
    alpha, alpha_block, _ = make_paper(owner, pid)
    beta, _, _ = make_paper(owner, pid)
    other_pid = owner.new_project()["id"]
    foreign_dimension = create_dimension(owner, other_pid, "Foreign")

    metric = create_dimension(owner, pid, "评价指标")
    put_custom_cell(owner, pid, alpha["id"], metric["id"], "Accuracy", alpha_block)
    put_custom_cell(owner, pid, beta["id"], metric["id"], "F1")
    put_cell(owner, pid, alpha["id"], "method", "A")
    put_cell(owner, pid, beta["id"], "method", "B")
    put_cell(owner, pid, alpha["id"], "dataset", "ImageNet")
    put_cell(owner, pid, beta["id"], "dataset", "ImageNet")

    data = comparison(owner, pid, [alpha["id"], beta["id"]]).json()
    keys = [item["key"] for item in data["dimensions"]]
    assert keys == [
        "question",
        "method",
        "dataset",
        "innovation",
        "limitations",
        f"custom:{metric['id']}",
    ]
    metric_dimension = by_key(data)[f"custom:{metric['id']}"]
    assert metric_dimension["is_condition"] is True
    assert metric_dimension["condition_kind"] == "metric"
    assert metric_dimension["comparability"]["status"] == "not_comparable"
    # The metric mismatch makes the content dimensions non-comparable too.
    assert by_key(data)["method"]["comparability"]["status"] == "not_comparable"
    assert "评价指标" in by_key(data)["method"]["comparability"]["reason"]

    # Explicit dimensions are canonicalised: fixed order, not request order.
    selected = comparison(
        owner, pid, [alpha["id"], beta["id"]], dimensions=["dataset", "method"]
    )
    assert selected.status_code == 200, selected.text
    assert [item["key"] for item in selected.json()["dimensions"]] == ["method", "dataset"]

    unknown = comparison(
        owner, pid, [alpha["id"], beta["id"]], dimensions=["not-a-dimension"]
    )
    assert unknown.status_code == 422
    assert unknown.json()["error"]["code"] == "invalid_comparison_dimension"

    duplicate = comparison(
        owner, pid, [alpha["id"], beta["id"]], dimensions=["method", "method"]
    )
    assert duplicate.status_code == 422
    assert duplicate.json()["error"]["code"] == "duplicate_comparison_dimension"

    foreign = comparison(
        owner,
        pid,
        [alpha["id"], beta["id"]],
        dimensions=[f"custom:{foreign_dimension['id']}"],
    )
    assert foreign.status_code == 422
    assert foreign.json()["error"]["code"] == "invalid_comparison_dimension"


def test_c7_permissions_viewer_and_archived_projects_read(owner: Account, outsider: Account):
    pid = owner.new_project()["id"]
    alpha, _, _ = make_paper(owner, pid)
    beta, _, _ = make_paper(owner, pid)
    put_cell(owner, pid, alpha["id"], "dataset", "ImageNet")
    put_cell(owner, pid, beta["id"], "dataset", "ImageNet")
    viewer = add_member(owner, "viewer")

    assert comparison(outsider, pid, [alpha["id"], beta["id"]]).status_code == 404
    allowed = comparison(viewer, pid, [alpha["id"], beta["id"]])
    assert allowed.status_code == 200, allowed.text
    assert allowed.headers["cache-control"] == "private, no-store"

    archived = owner.client.patch(
        f"/api/v1/projects/{pid}",
        json={"expected_version": 1, "status": "archived"},
    )
    assert archived.status_code == 200, archived.text
    still_readable = comparison(viewer, pid, [alpha["id"], beta["id"]])
    assert still_readable.status_code == 200
    assert still_readable.json()["paper_count"] == 2


def test_c9_an_empty_matrix_is_explicit_and_utc(owner: Account):
    pid = owner.new_project()["id"]
    alpha, _, _ = make_paper(owner, pid)
    beta, _, _ = make_paper(owner, pid)

    data = comparison(owner, pid, [alpha["id"], beta["id"]]).json()
    assert data["state"] == "no_cells"
    assert data["state_label"] == "矩阵尚未填写"
    assert data["ranking"] == "none"
    assert datetime.fromisoformat(data["generated_at"]).tzinfo == UTC
    for dimension in data["dimensions"]:
        assert dimension["missing_count"] == 2
        assert all(cell["missing"] and cell["text"] is None for cell in dimension["cells"])
    # The fixed dataset column is a condition with no recorded value: review, not a guess.
    assert all(
        condition["status"] == "needs_manual_review" for condition in data["conditions"]
    )
