"""Version-scoped structure projection from the worker's published parsed blocks."""

import json
import sys
from pathlib import Path

import pytest

from researchos.config import get_settings
from researchos.parsers.pdfium_parser import _heading_indices
from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.pdf_samples import (
    bold_heading_pdf,
    heading_pdf,
    heading_variants_pdf,
    native_outline_pdf,
    one_line_cover_pdf,
    text_pdf,
    two_column_headings_pdf,
)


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


def test_pdfium_font_size_headings_are_projected_without_docling(
    owner: Account, monkeypatch: pytest.MonkeyPatch
):
    """The default parser can give a conservative outline without installing Docling."""
    monkeypatch.setattr(get_settings(), "docling_python", "")
    monkeypatch.setattr(get_settings(), "parser_default", "pdfium")
    project = owner.new_project()["id"]
    upload = owner.upload(project, heading_pdf())
    assert upload.status_code == 202, upload.text
    paper = upload.json()
    assert paper["parse_job"]["parser"] == "pdfium"
    assert Worker().run_once()
    version_id = paper["current_version"]["id"]
    data = owner.client.get(
        f"/api/v1/projects/{project}/papers/{paper['id']}/versions/{version_id}/structure"
    ).json()

    assert data["parser"] == "pdfium"
    assert data["docling_available"] is False
    assert [(item["kind"], item["title"], item["page_no"]) for item in data["items"]] == [
        ("section_header", "1 Introduction", 1),
        ("section_header", "2 Methods", 2),
    ]
    assert all(item["bbox"] is not None for item in data["items"])


def _parse_structure(
    owner: Account, monkeypatch: pytest.MonkeyPatch, data: bytes
) -> tuple[dict, dict]:
    monkeypatch.setattr(get_settings(), "docling_python", "")
    monkeypatch.setattr(get_settings(), "parser_default", "pdfium")
    project = owner.new_project()["id"]
    upload = owner.upload(project, data)
    assert upload.status_code == 202, upload.text
    paper = upload.json()
    assert paper["parse_job"]["parser"] == "pdfium"
    assert Worker().run_once()
    base = f"/api/v1/projects/{project}/papers/{paper['id']}"
    detail = owner.client.get(base).json()
    structure = owner.client.get(f"{base}/versions/{paper['current_version']['id']}/structure")
    assert structure.status_code == 200, structure.text
    return structure.json(), detail


def test_pdfium_two_column_headings_need_body_in_their_own_column(
    owner: Account, monkeypatch: pytest.MonkeyPatch
):
    structure, _ = _parse_structure(owner, monkeypatch, two_column_headings_pdf())
    titles = [item["title"] for item in structure["items"]]
    assert [(item["kind"], item["title"], item["page_no"]) for item in structure["items"]] == [
        ("section_header", "1 Introduction", 1),
        ("section_header", "2 Background", 1),
    ]
    # The header repeats on all three pages; the decoy has only other-column body below.
    assert "RUNNING HEADER" not in titles
    assert "3 Decoy Title" not in titles
    assert all(item["bbox"] is not None for item in structure["items"])


def test_pdfium_numbered_all_caps_and_readme_headings(
    owner: Account, monkeypatch: pytest.MonkeyPatch
):
    structure, _ = _parse_structure(owner, monkeypatch, heading_variants_pdf())
    titles = [item["title"] for item in structure["items"]]
    assert titles == ["2.1 Methods", "3. Results", "INTRODUCTION", "DISCUSSION", "## Overview"]
    # Larger page numbers, equations and author lists stay text.
    assert "Page 7" not in titles
    assert "E = mc^2" not in titles
    assert "Alice Smith, Bob Jones, Carol Lee" not in titles


def test_pdfium_cjk_headings_are_classified_without_a_cjk_font():
    """fpdf2's core fonts cannot embed CJK, so this checks the located-line classifier."""

    def line(text: str, top: float, bottom: float, size: float, bold: bool = False):
        return (text, (0.05, 1 - bottom, 0.55, 1 - top), [None] * len(text), size, bold)

    lines = [
        line("一、引言", 0.06, 0.10, 16, bold=True),
        line("第一段正文说明研究内容。", 0.14, 0.18, 10),
        line("第二段正文继续说明。", 0.18, 0.22, 10),
        line("图 1 标题", 0.30, 0.34, 16, bold=True),
        line("图注正文第一行。", 0.38, 0.42, 10),
        line("图注正文第二行。", 0.42, 0.46, 10),
        line("2 方法", 0.50, 0.54, 11, bold=True),
        line("方法正文第一行。", 0.58, 0.62, 10),
        line("方法正文第二行。", 0.62, 0.66, 10),
    ]
    assert _heading_indices(lines, 10.0, (0.0, 0.0, 1.0, 1.0), 0) == {0, 6}


def test_pdfium_regular_12pt_line_is_not_a_heading_without_bold(
    owner: Account, monkeypatch: pytest.MonkeyPatch
):
    structure, _ = _parse_structure(owner, monkeypatch, bold_heading_pdf())
    assert [(item["kind"], item["title"], item["page_no"]) for item in structure["items"]] == [
        ("section_header", "Abstract", 1)
    ]


def test_pdfium_one_line_cover_page_has_no_headings(
    owner: Account, monkeypatch: pytest.MonkeyPatch
):
    structure, _ = _parse_structure(owner, monkeypatch, one_line_cover_pdf())
    assert structure["items"] == []


def test_pdfium_native_outline_supplies_flat_font_size_sections(
    owner: Account, monkeypatch: pytest.MonkeyPatch
):
    structure, detail = _parse_structure(owner, monkeypatch, native_outline_pdf())
    items = structure["items"]
    assert [(item["kind"], item["title"], item["page_no"]) for item in items] == [
        ("section_header", "1 Introduction", 1),
        ("section_header", "2 Methods", 2),
        ("section_header", "3 Results", 3),
        ("section_header", "4 Discussion", 4),
    ]
    # The printed heading keeps its font-size cue; outline entries are page-level only.
    assert items[0]["bbox"] is not None
    assert all(item["bbox"] is None for item in items[1:])
    warnings = detail["parse_job"]["result"]["warnings"]
    assert any("PDF outline" in warning for warning in warnings)
