"""S024: immutable manuscript, citation integrity and textual comparison."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from os import environ
from zipfile import ZipFile

import pytest
from defusedxml.ElementTree import fromstring
from pypdf import PdfReader

from researchos.manuscript_chapters import section_structure
from researchos.worker import Worker
from tests.conftest import add_member
from tests.pdf_samples import text_pdf

WORD_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


def setup(owner):
    project = owner.new_project()["id"]
    qbase = f"/api/v1/projects/{project}/research-questions"
    question = owner.client.post(qbase, json={"question": "How to replicate?"}).json()["id"]
    return project, f"{qbase}/{question}"


def upload(owner, project):
    response = owner.upload(project, text_pdf())
    assert response.status_code == 202
    paper = response.json()
    path = f"/api/v1/projects/{project}/papers/{paper['id']}"
    version = paper["current_version"]["id"]
    assert Worker().run_once()
    block = owner.client.get(f"{path}/versions/{version}/blocks").json()["items"][0]
    return path, version, block


def test_manuscript_history_and_citation_scope(owner, outsider):
    project, question = setup(owner)
    base = f"{question}/manuscript"
    paper, version, block = upload(owner, project)
    other, _ = setup(owner)
    _, _, foreign = upload(owner, other)
    viewer = add_member(owner, "viewer")
    result = owner.client.put(
        f"{question}/plan",
        json={
            "title": "Plan",
            "method": "Measure",
            "validation": "Replicate",
            "expected_version": 0,
        },
    )
    assert result.status_code == 200
    cite = {"key": "source1", "block_id": block["id"]}
    payload = {
        "title": "Replication",
        "outline": "Methods",
        "draft": "Old draft [[cite:source1]]",
        "plan_version": 1,
        "citations": [cite],
        "expected_version": 0,
    }
    assert viewer.client.get(base).json() == {"latest": None, "versions": [], "has_more": False}
    assert viewer.client.put(base, json=payload).status_code == 403
    assert outsider.client.get(base).status_code == 404
    assert owner.client.get(base.replace(project, other)).status_code == 404
    assert owner.client.put(base, json={**payload, "plan_version": 2}).status_code == 404
    assert (
        owner.client.put(
            base, json={**payload, "citations": [{**cite, "block_id": foreign["id"]}]}
        ).status_code
        == 404
    )
    for invalid in (
        {"citations": []},
        {"citations": [cite, cite]},
        {"draft": "[[cite:source 1]]"},
        {"outline": "", "draft": "", "citations": []},
    ):
        assert owner.client.put(base, json={**payload, **invalid}).status_code == 422
    response = owner.client.put(base, json=payload)
    assert response.status_code == 200, response.text
    first = response.json()
    assert first["citations"][0]["status"] == "current"
    assert first["citations"][0]["version_id"] == version
    assert first["citations"][0]["content_hash"] == block["content_hash"]
    assert owner.client.put(base, json=payload).status_code == 409
    second = owner.client.put(
        base, json={**payload, "draft": "New draft [[cite:source1]]", "expected_version": 1}
    ).json()
    assert second["manuscript_id"] == first["manuscript_id"] and second["id"] != first["id"]
    page = viewer.client.get(base, params={"limit": 1}).json()
    assert page["latest"] == second and page["has_more"] and len(page["versions"]) == 1
    compare = viewer.client.get(f"{base}/compare?before=1&after=2")
    assert compare.headers["cache-control"] == "private, no-store"
    assert "-Old draft [[cite:source1]]" in compare.json()["lines"]
    assert "+New draft [[cite:source1]]" in compare.json()["lines"]
    assert viewer.client.get(f"{base}/compare?before=1&after=1").status_code == 422
    assert viewer.client.get(f"{base}/versions/1").json() == first
    assert owner.client.post(f"{paper}/versions/{version}/parse").status_code == 202
    assert Worker().run_once()
    assert (
        viewer.client.get(f"{base}/versions/1").json()["citations"][0]["status"]
        == "superseded_parse"
    )
    assert owner.client.put(base, json={**payload, "expected_version": 2}).status_code == 404
    assert (
        owner.client.post(
            f"{paper}/versions",
            content=text_pdf(),
            params={"filename": "new.pdf"},
            headers={"Content-Type": "application/pdf"},
        ).status_code
        == 202
    )
    assert Worker().run_once()
    assert (
        viewer.client.get(f"{base}/versions/1").json()["citations"][0]["status"]
        == "superseded_version"
    )
    assert owner.client.delete(paper).status_code == 204
    old = viewer.client.get(f"{base}/versions/1").json()
    assert old == {**first, "citations": [{**first["citations"][0], "status": "missing"}]}
    assert (
        owner.client.patch(
            f"/api/v1/projects/{project}", json={"status": "archived", "expected_version": 1}
        ).status_code
        == 200
    )
    assert owner.client.put(base, json={**payload, "expected_version": 2}).status_code == 409
    assert viewer.client.get(base).status_code == 200


def test_versioned_artifacts_keep_citations_and_escape_untrusted_content(owner, outsider, settings):
    project, question = setup(owner)
    base = f"{question}/manuscript"
    paper, version, block = upload(owner, project)
    viewer = add_member(owner, "viewer")
    payload = {
        "title": "中文稿件",
        "outline": "研究大纲",
        "draft": r"实验结论 [[cite:source1]] \input{private.txt} <script>alert(1)</script>",
        "citations": [{"key": "source1", "block_id": block["id"]}],
        "expected_version": 0,
    }
    saved = owner.client.put(base, json=payload)
    assert saved.status_code == 200, saved.text
    assert owner.client.put(
        base, json={**payload, "draft": "新版稿件", "citations": [], "expected_version": 1}
    ).status_code == 200
    assert owner.client.delete(paper).status_code == 204
    url = f"{base}/versions/1/export"
    assert outsider.client.get(url, params={"format": "docx"}).status_code == 404
    missing = viewer.client.get(url.replace("/1/", "/99/"), params={"format": "tex"})
    assert missing.status_code == 404
    assert owner.client.get(url, params={"format": "html"}).status_code == 422

    download = viewer.client.get(url, params={"format": "docx"})
    assert download.status_code == 200 and download.headers["cache-control"] == "private, no-store"
    assert download.headers["content-type"].endswith("wordprocessingml.document")
    assert download.headers["content-disposition"].endswith('-v1.docx"')
    with ZipFile(BytesIO(download.content)) as archive:
        body = fromstring(archive.read("word/document.xml"))
        styles = fromstring(archive.read("word/styles.xml"))
        document = "\n".join(node.text or "" for node in body.findall(".//w:t", WORD_NS))
        fonts = styles.find(".//w:rFonts", WORD_NS)
        assert fonts is not None
        assert fonts.get("{" + WORD_NS["w"] + "}eastAsia") == "Noto Serif CJK SC"
        assert "[Content_Types].xml" in archive.namelist()
    assert "中文稿件" in document and "实验结论" in document and "新版稿件" not in document
    assert r"\input{private.txt}" in document and "<script>alert(1)</script>" in document
    assert "[[cite:source1]]" in document and "来源已不可用" in document
    assert version in document and block["id"] in document and block["content_hash"] in document

    tex = viewer.client.get(url, params={"format": "tex"})
    assert tex.status_code == 200 and "application/x-tex" in tex.headers["content-type"]
    assert tex.headers["content-disposition"].endswith('-v1.tex"')
    assert r"\documentclass" in tex.text and r"\begin{document}" in tex.text
    assert "中文稿件" in tex.text and "[[cite:source1]]" in tex.text and "新版稿件" not in tex.text
    assert r"\textbackslash{}input\{private.txt\}" in tex.text
    assert r"\input{private.txt}" not in tex.text
    assert "来源已不可用" in tex.text and version in tex.text

    settings.set(manuscript_xelatex_binary="")
    unavailable = viewer.client.get(url, params={"format": "pdf"})
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "manuscript_pdf_unavailable"
    assert "private.txt" not in unavailable.text and "中文稿件" not in unavailable.text
    assert "content-disposition" not in unavailable.headers


@pytest.mark.skipif(environ.get("TEST_MANUSCRIPT_PDF") != "1", reason="requires local PDF runtime")
def test_xelatex_download_contains_chinese_and_literal_commands(owner):
    _, question = setup(owner)
    base = f"{question}/manuscript"
    saved = owner.client.put(
        base,
        json={"title": "实验汇报", "draft": r"实验结果 \input{private.txt}", "expected_version": 0},
    )
    assert saved.status_code == 200, saved.text
    result = owner.client.get(f"{base}/versions/1/export", params={"format": "pdf"})
    assert result.status_code == 200, result.text
    assert result.headers["content-type"] == "application/pdf"
    assert result.headers["content-disposition"].endswith('-v1.pdf"')
    assert result.content.startswith(b"%PDF-")
    text = "".join(
        "".join(page.extract_text().split()) for page in PdfReader(BytesIO(result.content)).pages
    )
    assert "实验汇报" in text and "实验结果" in text and "input{private.txt}" in text


def test_manuscript_version_exposes_deterministic_section_structure(owner, outsider):
    """WRITE-06: ordered sections come only from saved ATX headings, per version."""
    project, question = setup(owner)
    base = f"{question}/manuscript"
    outline = "# Introduction\n\n## Background\nbody\n### Deep\n"
    draft = "# Abstract\ntext\n## Methods\n### Results\n"
    saved = owner.client.put(
        base,
        json={"title": "Structured", "outline": outline, "draft": draft, "expected_version": 0},
    )
    assert saved.status_code == 200, saved.text
    structure = saved.json()["structure"]
    assert [
        (row["source"], row["level"], row["title"], row["line"], row["offset"])
        for row in structure
    ] == [
        ("outline", 1, "Introduction", 1, 0),
        ("outline", 2, "Background", 3, 16),
        ("outline", 3, "Deep", 5, 35),
        ("draft", 1, "Abstract", 1, 0),
        ("draft", 2, "Methods", 3, 16),
        ("draft", 3, "Results", 4, 27),
    ]
    # The structure is bound to the version and read back identically by any reader.
    read = outsider.client.get(f"{base}/versions/1")
    assert read.status_code == 404
    assert owner.client.get(f"{base}/versions/1").json()["structure"] == structure

    # A version whose saved text has no headings reports an explicit empty list.
    plain = owner.client.put(
        base,
        json={
            "title": "Plain",
            "outline": "plain outline",
            "draft": "no headings",
            "expected_version": 1,
        },
    ).json()
    assert plain["structure"] == []
    assert owner.client.get(f"{base}/versions/2").json()["structure"] == []
    # Headings inside a fenced code block are text, not sections.
    fenced = owner.client.put(
        base,
        json={
            "title": "Fenced",
            "draft": "```\n# not a heading\n```\n## Real",
            "expected_version": 2,
        },
    ).json()
    assert [(row["title"], row["level"]) for row in fenced["structure"]] == [("Real", 2)]
    # Empty content yields no sections rather than fabricated chapters.
    assert section_structure("", "") == []


def test_manuscript_concurrent_create_and_diff_cap(owner):
    _, question = setup(owner)
    base = f"{question}/manuscript"
    draft = "\n".join(f"original {i}" for i in range(510))
    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(
            pool.map(
                lambda title: (
                    owner.client.put(
                        base,
                        json={
                            "title": title,
                            "draft": draft,
                            "expected_version": 0,
                        },
                    ).status_code
                ),
                ["First", "Second"],
            )
        )
    assert sorted(result) == [200, 409]
    assert (
        owner.client.put(
            base, json={"title": "Revised", "draft": "Different", "expected_version": 1}
        ).status_code
        == 200
    )
    result = owner.client.get(f"{base}/compare?before=1&after=2").json()
    assert result["truncated"] is True and len(result["lines"]) == 500
