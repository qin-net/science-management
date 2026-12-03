"""WRITE-01: structured, versioned rich documents with real project references."""

import copy
import uuid
from datetime import datetime
from io import BytesIO
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring

from researchos.worker import Worker
from tests.conftest import add_member
from tests.pdf_samples import figure_pdf

WORD_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


def setup(owner):
    project = owner.new_project()["id"]
    qbase = f"/api/v1/projects/{project}/research-questions"
    question = owner.client.post(qbase, json={"question": "How should we write?"}).json()["id"]
    return project, f"{qbase}/{question}"


def prepare(owner, *, key="ref1"):
    """One parsed paper with a real figure, real block and a project export key."""
    project, question = setup(owner)
    uploaded = owner.upload(project, figure_pdf())
    assert uploaded.status_code == 202, uploaded.text
    paper = uploaded.json()
    version_id = paper["current_version"]["id"]
    assert Worker().run_once()
    path = f"/api/v1/projects/{project}/papers/{paper['id']}"
    figures = owner.client.get(f"{path}/versions/{version_id}/figures").json()["items"]
    figure = next(item for item in figures if item["has_image"])
    blocks = owner.client.get(f"{path}/versions/{version_id}/blocks").json()["items"]
    block = next(item for item in blocks if item["text"].strip())
    paper = owner.client.get(path).json()
    keyed = owner.client.patch(
        path,
        json={"citation_key": key, "expected_citation_key": paper["citation_key"]},
    )
    assert keyed.status_code == 200, keyed.text
    paper = keyed.json()
    return {
        "project": project,
        "question": question,
        "paper": paper,
        "version_id": version_id,
        "figure_id": figure["id"],
        "block": block,
    }


def add_run_and_artifact(owner, project):
    root = f"/api/v1/projects/{project}/experiment-runs"
    run = owner.client.post(
        root,
        json={
            "title": "External run",
            "commit": "a" * 40,
            "seed": 1,
            "outcome": "completed",
            "dataset_version": "v1",
            "environment": "CPU",
            "result": "Completed",
        },
    )
    assert run.status_code == 201, run.text
    artifact = owner.client.post(
        f"{root}/{run.json()['id']}/artifacts",
        params={"filename": "result.png"},
        content=b"\x89PNG\r\n",
    )
    assert artifact.status_code == 201, artifact.text
    return run.json()["id"], artifact.json()["id"]


def save_plain(owner, question, *, title="Draft", draft="Original draft"):
    response = owner.client.put(
        f"{question}/manuscript",
        json={"title": title, "outline": "Outline", "draft": draft, "expected_version": 0},
    )
    assert response.status_code == 200, response.text
    return response.json()


def rich_url(question, number):
    return f"{question}/manuscript/versions/{number}/rich-doc"


def document(prepared, run_id, artifact_id):
    block = prepared["block"]
    return {
        "schema_version": 1,
        "blocks": [
            {"id": "b1", "type": "heading", "level": 2, "text": "方法"},
            {"id": "b2", "type": "paragraph", "text": "一段正文。"},
            {
                "id": "b3",
                "type": "table",
                "caption": "结果",
                "rows": [["方法", "数值"], ["基线", "71"]],
            },
            {
                "id": "b4",
                "type": "image",
                "source": "figure",
                "reference_id": prepared["figure_id"],
                "paper_id": prepared["paper"]["id"],
                "version_id": prepared["version_id"],
                "caption": "系统结构",
            },
            {
                "id": "b5",
                "type": "image",
                "source": "artifact",
                "reference_id": artifact_id,
                "run_id": run_id,
                "caption": "结果附件",
            },
            {"id": "b6", "type": "formula", "latex": "E=mc^2", "caption": "能量"},
            {"id": "b7", "type": "citation", "key": "ref1"},
            {
                "id": "b8",
                "type": "evidence",
                "paper_id": prepared["paper"]["id"],
                "block_id": block["id"],
                "quote": block["text"],
                # Deliberately forged: the server must write the real snapshots.
                "version_id": str(uuid.uuid4()),
                "page_no": 99,
                "content_hash": "forged",
            },
        ],
    }


def put_doc(owner, question, number, rich_doc, expected_version=None):
    return owner.client.put(
        rich_url(question, number),
        json={
            "expected_version": number if expected_version is None else expected_version,
            "rich_doc": rich_doc,
        },
    )


def test_all_block_types_are_ordered_versioned_and_derived_snapshots(owner):
    prepared = prepare(owner)
    project, question = prepared["project"], prepared["question"]
    run_id, artifact_id = add_run_and_artifact(owner, project)
    save_plain(owner, question)
    assert owner.client.get(rich_url(question, 1)).json()["rich_doc"] is None

    doc = document(prepared, run_id, artifact_id)
    saved = put_doc(owner, question, 1, doc)
    assert saved.status_code == 200, saved.text
    result = saved.json()
    assert result["version_no"] == 2
    assert result["manuscript_id"] == saved.json()["manuscript_id"]
    assert [block["id"] for block in result["rich_doc"]["blocks"]] == [
        "b1", "b2", "b3", "b4", "b5", "b6", "b7", "b8",
    ]
    assert [block["type"] for block in result["rich_doc"]["blocks"]] == [
        "heading", "paragraph", "table", "image", "image", "formula", "citation", "evidence",
    ]
    evidence = result["rich_doc"]["blocks"][-1]
    assert evidence["version_id"] == prepared["version_id"]
    assert evidence["page_no"] == prepared["block"]["page_no"]
    assert evidence["content_hash"] == prepared["block"]["content_hash"]
    assert evidence["quote"] == prepared["block"]["text"]
    assert datetime.fromisoformat(result["created_at"]).tzinfo is not None

    # Every read path returns the same stored document, including the latest listing.
    assert owner.client.get(rich_url(question, 2)).json()["rich_doc"] == result["rich_doc"]
    latest = owner.client.get(f"{question}/manuscript").json()["latest"]
    assert latest["rich_doc"] == result["rich_doc"]
    assert owner.client.get(f"{question}/manuscript/versions/1").json()["rich_doc"] is None
    assert owner.client.get(rich_url(question, 1)).json()["rich_doc"] is None

    # A second save is a new version; version 2 never changes.
    again = put_doc(owner, question, 2, doc)
    assert again.status_code == 200, again.text
    assert again.json()["version_no"] == 3
    assert again.json()["rich_doc"]["blocks"] == result["rich_doc"]["blocks"]
    assert owner.client.get(rich_url(question, 2)).json()["rich_doc"] == result["rich_doc"]
    conflict = put_doc(owner, question, 2, doc)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "version_conflict"


def test_schema_bounds_and_chinese_block_errors(owner):
    _, question = setup(owner)
    save_plain(owner, question)

    bad_blocks = [
        {"id": "b1", "type": "heading", "level": 0, "text": "x"},
        {"id": "b1", "type": "heading", "level": 7, "text": "x"},
        {"id": "b1", "type": "paragraph", "text": "   "},
        {"id": "b1", "type": "paragraph", "text": "x" * 4001},
        {"id": "b1", "type": "table", "rows": [["x"]] * 21},
        {"id": "b1", "type": "table", "rows": [["x", "y"], ["z"]]},
        {"id": "b1", "type": "table", "rows": [["x" * 301]]},
        {"id": "b1", "type": "formula", "latex": ""},
        {"id": "b1", "type": "citation", "key": "bad key"},
        {"id": "b1", "type": "image", "source": "figure", "reference_id": "not-a-uuid"},
        {"id": "b1", "type": "nothing", "text": "x"},
        {"id": "b1", "type": "paragraph", "text": "has\x00nul"},
    ]
    for block in bad_blocks:
        response = put_doc(owner, question, 1, {"schema_version": 1, "blocks": [block]})
        assert response.status_code == 422, (block, response.text)
        error = response.json()["error"]
        assert error["code"] == "rich_doc_invalid"
        assert "第 1 个" in error["message"]
        assert error["details"]["block_index"] == 0

    duplicate = {
        "schema_version": 1,
        "blocks": [
            {"id": "same", "type": "paragraph", "text": "a"},
            {"id": "same", "type": "paragraph", "text": "b"},
        ],
    }
    response = put_doc(owner, question, 1, duplicate)
    assert response.status_code == 422
    assert "富文本文档" in response.json()["error"]["message"]

    too_many = {
        "schema_version": 1,
        "blocks": [
            {"id": f"b{index}", "type": "paragraph", "text": "x"}
            for index in range(101)
        ],
    }
    assert put_doc(owner, question, 1, too_many).status_code == 422

    oversized = {
        "schema_version": 1,
        "blocks": [
            {"id": f"b{index}", "type": "paragraph", "text": "字" * 4000}
            for index in range(16)
        ],
    }
    response = put_doc(owner, question, 1, oversized)
    assert response.status_code == 422
    assert "过长" in response.json()["error"]["message"]

    # No failed validation may append a version.
    listing = owner.client.get(f"{question}/manuscript").json()
    assert listing["latest"]["version_no"] == 1
    assert [row["version_no"] for row in listing["versions"]] == [1]


def test_real_references_cross_project_rejection_and_permissions(owner, outsider):
    prepared = prepare(owner)
    project, question = prepared["project"], prepared["question"]
    run_id, artifact_id = add_run_and_artifact(owner, project)
    save_plain(owner, question)

    other = prepare(owner, key="foreign1")
    other_run, other_artifact = add_run_and_artifact(owner, other["project"])
    viewer = add_member(owner, "viewer")

    base = document(prepared, run_id, artifact_id)

    def with_block(block):
        return {**copy.deepcopy(base), "blocks": [block]}

    cases = [
        {"id": "b1", "type": "citation", "key": "doesnotexist"},
        {
            "id": "b1",
            "type": "evidence",
            "paper_id": prepared["paper"]["id"],
            "block_id": other["block"]["id"],
            "quote": other["block"]["text"],
        },
        {
            "id": "b1",
            "type": "evidence",
            "paper_id": prepared["paper"]["id"],
            "block_id": prepared["block"]["id"],
            "quote": "not a verbatim substring",
        },
        {
            "id": "b1",
            "type": "image",
            "source": "figure",
            "reference_id": other["figure_id"],
            "paper_id": other["paper"]["id"],
            "version_id": other["version_id"],
            "caption": "foreign",
        },
        {
            "id": "b1",
            "type": "image",
            "source": "artifact",
            "reference_id": other_artifact,
            "run_id": other_run,
            "caption": "foreign",
        },
        {
            "id": "b1",
            "type": "image",
            "source": "artifact",
            "reference_id": other_artifact,
            "run_id": run_id,
            "caption": "different project artifact",
        },
    ]
    for block in cases:
        response = put_doc(owner, question, 1, with_block(block))
        assert response.status_code == 422, (block, response.text)
        error = response.json()["error"]
        assert error["code"] == "rich_doc_invalid"
        assert error["details"]["block_index"] == 0

    # A foreign citation key is not accepted merely because it exists elsewhere.
    foreign_key = put_doc(
        owner,
        question,
        1,
        with_block({"id": "b1", "type": "citation", "key": other["paper"]["citation_key"]}),
    )
    assert foreign_key.status_code == 422

    assert put_doc(viewer, question, 1, base).status_code == 403
    assert viewer.client.get(rich_url(question, 1)).status_code == 200
    assert outsider.client.get(rich_url(question, 1)).status_code == 404
    assert owner.client.get(rich_url(question, 99)).status_code == 404
    assert owner.client.get(f"{question}/manuscript").json()["latest"]["version_no"] == 1

    project_row = owner.client.get(f"/api/v1/projects/{project}").json()
    assert owner.client.patch(
        f"/api/v1/projects/{project}",
        json={"status": "archived", "expected_version": project_row["version"]},
    ).status_code == 200
    archived = put_doc(owner, question, 1, base)
    assert archived.status_code == 409
    assert archived.json()["error"]["code"] == "project_archived"
    assert viewer.client.get(rich_url(question, 1)).status_code == 200


def test_backward_compatibility_carry_forward_and_exports(owner):
    _, question = setup(owner)
    first = save_plain(owner, question)
    assert first["rich_doc"] is None
    assert owner.client.get(rich_url(question, 1)).json()["rich_doc"] is None

    plain_second = owner.client.put(
        f"{question}/manuscript",
        json={
            "title": "Draft",
            "outline": "Outline",
            "draft": "Revised plain draft",
            "expected_version": 1,
        },
    )
    assert plain_second.status_code == 200, plain_second.text
    assert plain_second.json()["rich_doc"] is None

    rich = put_doc(
        owner,
        question,
        2,
        {"schema_version": 1, "blocks": [{"id": "b1", "type": "formula", "latex": "E=mc^2"}]},
    )
    assert rich.status_code == 200, rich.text
    assert rich.json()["version_no"] == 3

    # A normal plain-text revision keeps the rich document instead of dropping it.
    plain_third = owner.client.put(
        f"{question}/manuscript",
        json={
            "title": "Draft",
            "outline": "Outline",
            "draft": "Another plain revision",
            "expected_version": 3,
        },
    )
    assert plain_third.status_code == 200, plain_third.text
    assert plain_third.json()["version_no"] == 4
    assert plain_third.json()["rich_doc"]["blocks"][0]["latex"] == "E=mc^2"

    # The rich document is not part of the export path.
    tex = owner.client.get(f"{question}/manuscript/versions/3/export", params={"format": "tex"})
    assert tex.status_code == 200
    assert "Another plain revision" not in tex.text
    assert "Revised plain draft" in tex.text
    assert "E=mc^2" not in tex.text

    docx = owner.client.get(f"{question}/manuscript/versions/3/export", params={"format": "docx"})
    assert docx.status_code == 200
    with ZipFile(BytesIO(docx.content)) as archive:
        body = fromstring(archive.read("word/document.xml"))
        text = "\n".join(node.text or "" for node in body.findall(".//w:t", WORD_NS))
    assert "Revised plain draft" in text
    assert "E=mc^2" not in text

    # compare still diffs only outline and draft, so a rich-only version has no diff.
    diff = owner.client.get(f"{question}/manuscript/compare?before=2&after=3").json()
    assert diff["lines"] == []
