"""Version-scoped structure projection from the worker's published parsed blocks."""

import json
import sys
from pathlib import Path

import pytest

from researchos.config import get_settings
from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.pdf_samples import text_pdf


@pytest.fixture
def structure_parser(tmp_path: Path) -> list[str]:
    payload = {
        "result": {
            "parser": "docling",
            "parser_version": "docling fixture",
            "page_count": 3,
            "blocks": [
                {
                    "page_no": 1,
                    "kind": "section_header",
                    "text": "Methods",
                    "bbox": [0.1, 0.2, 0.7, 0.3],
                    "granularity": "block",
                },
                {
                    "page_no": 2,
                    "kind": "table",
                    "text": "| score |\n| --- |\n| 42 |",
                    # A zero-area result can arise when an old parser clips a box.
                    "bbox": [0.0, 0.4, 0.0, 0.6],
                    "granularity": "block",
                },
                {
                    "page_no": 2,
                    "kind": "text",
                    "text": "Other text",
                    "bbox": None,
                    "granularity": "page",
                },
            ],
        }
    }
    script = tmp_path / "structure_parser.py"
    script.write_text(
        "import sys\nfrom pathlib import Path\n"
        f"Path(sys.argv[2]).write_text({json.dumps(payload)!r}, encoding='utf-8')\n",
        encoding="utf-8",
    )
    return [sys.executable, str(script)]


def test_structure_uses_the_published_version_and_keeps_reliable_page_links(
    owner: Account, monkeypatch: pytest.MonkeyPatch, structure_parser: list[str]
):
    settings = get_settings()
    monkeypatch.setattr(settings, "docling_python", sys.executable)
    monkeypatch.setattr(settings, "parser_default", "docling")
    project = owner.new_project()["id"]
    upload = owner.upload(project, text_pdf("Structured sample", pages=2))
    assert upload.status_code == 202, upload.text
    paper = upload.json()
    version_id = paper["current_version"]["id"]
    base = f"/api/v1/projects/{project}/papers/{paper['id']}"
    version_path = f"{base}/versions/{version_id}"
    endpoint = f"{version_path}/structure"

    unparsed = owner.client.get(endpoint).json()
    assert unparsed == {
        "version_id": version_id,
        "parse_job_id": None,
        "parser": None,
        "docling_available": True,
        "truncated": False,
        "items": [],
    }
    assert Worker(commands={"docling": structure_parser}).run_once()
    response = owner.client.get(endpoint)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    data = response.json()
    assert data["parser"] == "docling"
    assert data["parse_job_id"] == paper["parse_job"]["id"]
    assert [
        (item["kind"], item["title"], item["page_no"], item["bbox"]) for item in data["items"]
    ] == [
        ("section_header", "Methods", 1, [0.1, 0.2, 0.7, 0.3]),
        ("table", None, 2, None),
    ]
    assert [item["seq"] for item in data["items"]] == [0, 1]
    assert "42 |" not in response.text
    viewer = add_member(owner, "viewer")
    assert viewer.client.get(endpoint).json() == data
    assert sign_up().client.get(endpoint).status_code == 404
    forbidden = viewer.client.post(f"{version_path}/parse", params={"parser": "docling"})
    assert forbidden.status_code == 403

    # The latest attempt fails before publishing, so it cannot overwrite the old structure.
    assert owner.client.post(f"{version_path}/parse").status_code == 202
    assert Worker(commands={}).run_once() is False
    assert owner.client.get(base).json()["parse_job"]["error_code"] == "parser_unavailable"
    assert owner.client.get(endpoint).json() == data

    # A fresh PDF version and its eventual PDFium parse must never inherit these structure rows.
    monkeypatch.setattr(settings, "docling_python", "")
    replacement = owner.client.post(
        f"{base}/versions",
        content=text_pdf("Unstructured sample"),
        params={"filename": "replacement.pdf"},
        headers={"Content-Type": "application/pdf"},
    )
    assert replacement.status_code == 202, replacement.text
    new = replacement.json()
    assert new["parse_job"]["parser"] == "pdfium"
    assert Worker().run_once()
    new_version = new["current_version"]["id"]
    new_structure = owner.client.get(f"{base}/versions/{new_version}/structure").json()
    assert new_structure["parser"] == "pdfium"
    assert new_structure["items"] == []
    assert not new_structure["docling_available"]
    assert owner.client.get(endpoint).json()["items"] == data["items"]
    assert owner.client.get(endpoint).json()["parser"] == "docling"


def test_default_parser_falls_back_but_an_explicit_unavailable_request_is_rejected(
    owner: Account, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(get_settings(), "parser_default", "docling")
    monkeypatch.setattr(get_settings(), "docling_python", "")
    project = owner.new_project()["id"]
    upload = owner.upload(project, text_pdf())
    assert upload.status_code == 202, upload.text
    paper = upload.json()
    assert paper["parse_job"]["parser"] == "pdfium"
    assert Worker().run_once()
    version = paper["current_version"]["id"]
    url = f"/api/v1/projects/{project}/papers/{paper['id']}/versions/{version}/parse"
    explicit = owner.client.post(url, params={"parser": "docling"})
    assert explicit.status_code == 409
    assert explicit.json()["error"]["code"] == "parser_unavailable"
