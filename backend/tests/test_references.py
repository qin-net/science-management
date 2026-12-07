"""Reference list and in-text citation recognition (READ-05).

The pure tests exercise entry splitting, range expansion, author-year matching, unmatched and
uncited reporting, verbatim evidence and determinism. The API tests use a local fake Docling
script to publish real blocks and the local fake language model is never involved. GROBID is
always replaced with a local fake: no socket leaves the machine.
"""

import json
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import delete

from researchos import grobid
from researchos import reference_analysis as ra
from researchos.api import references as references_api
from researchos.db import get_engine
from researchos.models import PaperBlock
from researchos.worker import Worker
from tests.conftest import Account, add_member
from tests.pdf_samples import text_pdf

# --- pure analysis ----------------------------------------------------------------------------

B = ra.Block


def reference_blocks() -> list[ra.Block]:
    return [
        B(None, 0, 1, "text_line", "Prior work [1] and a range [2-3] matter."),
        B(None, 1, 1, "text_line", "Smith (2020) agrees, but an unknown [9] does not."),
        B(None, 2, 2, "section_header", "References"),
        B(
            None,
            3,
            2,
            "text_line",
            "[1] Smith, J. Scaling laws. Tests Journal, 2020. doi:10.1234/abc.1",
        ),
        B(None, 4, 2, "text_line", "[2] Doe, A. Data pipelines. Tests Conference, 2019."),
        B(None, 5, 2, "text_line", "[3] Roe, B. Evaluation. Tests Press, 2021."),
        B(None, 6, 2, "text_line", "[4] Poe, C. Unused appendix. Tests Press, 2018."),
    ]


def test_entry_parsing_keeps_fields_and_verbatim_evidence():
    result = ra.analyse(reference_blocks())
    first = result.references[0]
    assert first.number == 1
    assert first.label == "[1]"
    assert first.authors == ["Smith, J"]
    assert first.title == "Scaling laws"
    assert first.venue == "Tests Journal"
    assert first.year == 2020
    assert first.doi == "10.1234/abc.1"
    assert first.doi_status == "unverified"
    assert first.missing_fields == []
    assert first.raw_text == first.evidence[0].text
    assert first.raw_text.startswith("[1] Smith, J.")
    assert result.uncited_references == [4]


def test_doi_status_is_missing_or_invalid_but_never_fabricated():
    blocks = [
        B(None, 0, 1, "section_header", "References"),
        B(None, 1, 1, "reference", "[1] Roe, B. Evaluation. Tests Press, 2021."),
        B(
            None,
            2,
            1,
            "reference",
            "[2] Poe, C. Notes. Tests Press, 2021. doi:10.12/x",
        ),
    ]
    result = ra.analyse(blocks)
    assert [entry.doi_status for entry in result.references] == ["missing", "invalid_format"]
    assert [entry.doi for entry in result.references] == [None, "10.12/x"]


def test_numeric_markers_expand_ranges_and_report_partial_matches():
    blocks = [
        B(None, 0, 1, "text_line", "One [1], a span [2-4], and [1,3]."),
        B(None, 1, 1, "section_header", "References"),
        B(None, 2, 1, "reference", "[1] A. One. First. Venue, 2001."),
        B(None, 3, 1, "reference", "[2] B. Two. Second. Venue, 2002."),
        B(None, 4, 1, "reference", "[4] D. Four. Fourth. Venue, 2004."),
    ]
    result = ra.analyse(blocks)
    citations = {citation.raw_marker: citation for citation in result.citations}
    assert citations["[1]"].numbers == [1]
    assert citations["[2-4]"].numbers == [2, 3, 4]
    assert citations["[2-4]"].reference_indices == [2, 3]
    assert citations["[2-4]"].unresolved_numbers == [3]
    assert citations["[2-4]"].matched is True
    assert citations["[1,3]"].reference_indices == [1]
    assert citations["[1,3]"].unresolved_numbers == [3]


def test_author_year_matching_high_medium_and_ambiguous():
    blocks = [
        B(
            None,
            0,
            1,
            "text_line",
            "(Smith, 2020) and (Doe, 2020) agree; Someone (2018) is separate; Roe (2019).",
        ),
        B(None, 1, 1, "section_header", "References"),
        B(None, 2, 1, "reference", "[1] Smith, J. One. Venue, 2020."),
        B(None, 3, 1, "reference", "[2] Doe, A. Two. Venue, 2020."),
        B(None, 4, 1, "reference", "[3] Anonymous. Three. Venue, 2018."),
        B(None, 5, 1, "reference", "[4] Roe, B. Four. Venue, 2019."),
    ]
    result = ra.analyse(blocks)
    by_marker = {citation.raw_marker: citation for citation in result.citations}
    # Several entries share 2020, so a single surname hit is a low-confidence, ambiguous match.
    assert by_marker["(Smith, 2020)"].confidence == "low"
    assert by_marker["(Smith, 2020)"].reference_indices == [1]
    assert by_marker["(Smith, 2020)"].ambiguous is True
    assert by_marker["(Doe, 2020)"].confidence == "low"
    assert by_marker["(Doe, 2020)"].reference_indices == [2]
    assert by_marker["(Doe, 2020)"].ambiguous is True
    assert any("多个同年" in warning for warning in result.warnings)
    # The year is unique but the parsed author list has no matching surname.
    assert by_marker["Someone (2018)"].confidence == "medium"
    assert by_marker["Someone (2018)"].reference_indices == [3]
    assert by_marker["Roe (2019)"].confidence == "high"
    assert by_marker["Roe (2019)"].reference_indices == [4]

    ambiguous = ra.analyse(
        [
            B(None, 0, 1, "text_line", "(Nobody, 2020)"),
            B(None, 1, 1, "section_header", "References"),
            B(None, 2, 1, "reference", "[1] Smith, J. One. Venue, 2020."),
            B(None, 3, 1, "reference", "[2] Doe, A. Two. Venue, 2020."),
        ]
    )
    citation = ambiguous.citations[0]
    assert citation.matched is False
    assert citation.ambiguous is True
    assert any("无法唯一匹配" in warning for warning in ambiguous.warnings)


def test_unmatched_markers_and_uncited_references_are_separate():
    result = ra.analyse(reference_blocks())
    unmatched = [citation for citation in result.citations if not citation.matched]
    assert [citation.raw_marker for citation in unmatched] == ["[9]"]
    assert result.uncited_references == [4]
    assert all(citation.matched for citation in result.citations if citation.raw_marker != "[9]")


def test_every_evidence_slice_is_an_exact_source_substring():
    result = ra.analyse(reference_blocks())
    for entry in result.references:
        assert entry.raw_text == "\n".join(item.text for item in entry.evidence)
        for item in entry.evidence:
            assert item.block.text[item.start : item.end] == item.text
    for citation in result.citations:
        assert citation.block.text[citation.start : citation.end] == citation.raw_marker


def _snapshot(result: ra.Analysis) -> str:
    return json.dumps(
        {
            "references": [
                [
                    entry.index,
                    entry.number,
                    entry.authors,
                    entry.title,
                    entry.venue,
                    entry.year,
                    entry.doi,
                    entry.doi_status,
                    entry.raw_text,
                ]
                for entry in result.references
            ],
            "citations": [
                [
                    citation.raw_marker,
                    citation.style,
                    citation.reference_indices,
                    citation.confidence,
                    citation.unresolved_numbers,
                ]
                for citation in result.citations
            ],
            "uncited": result.uncited_references,
            "warnings": result.warnings,
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def test_analysis_is_deterministic():
    assert _snapshot(ra.analyse(reference_blocks())) == _snapshot(ra.analyse(reference_blocks()))


def test_reference_list_without_heading_is_inferred_from_a_second_half_run():
    blocks = [
        B(None, 0, 1, "text_line", "1. Introduction"),
        B(None, 1, 1, "text_line", "Ordinary body text."),
        B(None, 2, 1, "text_line", "2. A numbered section heading"),
        B(None, 3, 2, "text_line", "More body text."),
        B(None, 4, 2, "text_line", "[4] Doe, A. Data pipelines. Tests Conference, 2019."),
        B(None, 5, 2, "text_line", "[5] Roe, B. Evaluation. Tests Press, 2021."),
    ]
    result = ra.analyse(blocks)
    assert [entry.number for entry in result.references] == [4, 5]
    assert result.reference_heading_found is False
    assert any("未找到参考文献标题" in warning for warning in result.warnings)


def test_docling_reference_blocks_are_one_entry_each():
    first = "[1] Smith, J. Scaling laws. Tests Journal, 2020.\n[2] Doe, A. Data pipelines."
    blocks = [
        B(None, 0, 1, "reference", first),
        B(None, 1, 1, "reference", "[3] Roe, B. Evaluation. Tests Press, 2021."),
    ]
    result = ra.analyse(blocks)
    assert len(result.references) == 2
    assert [entry.number for entry in result.references] == [1, 3]
    assert result.references[0].raw_text == first


def test_numeric_range_cap_counts_inclusive_numbers():
    result = ra.analyse([B(None, 0, 1, "text_line", "Fifty [1-50], too many [1-51].")])
    by_marker = {citation.raw_marker: citation for citation in result.citations}
    assert by_marker["[1-50]"].numbers == list(range(1, 51))
    assert "[1-51]" not in by_marker


def test_citation_marker_cap_truncates_only_beyond_1000():
    exact = " ".join("[1]" for _ in range(ra.MAX_CITATION_MARKERS))
    at_cap = ra.analyse([B(None, 0, 1, "text_line", exact)])
    assert len(at_cap.citations) == ra.MAX_CITATION_MARKERS
    assert at_cap.truncated is False

    over = " ".join("[1]" for _ in range(ra.MAX_CITATION_MARKERS + 1))
    capped = ra.analyse([B(None, 0, 1, "text_line", over)])
    assert len(capped.citations) == ra.MAX_CITATION_MARKERS
    assert capped.truncated is True
    assert any("正文引文标记过多" in warning for warning in capped.warnings)


def _numbered_reference_list(count: int) -> list[ra.Block]:
    blocks = [B(None, 0, 1, "section_header", "References")]
    for number in range(1, count + 1):
        blocks.append(
            B(
                None,
                number,
                1,
                "text_line",
                f"[{number}] Author, A. Title {number}. Venue, 2020.",
            )
        )
    return blocks


def test_exactly_300_reference_entries_is_not_truncation_but_301_is():
    at_cap = ra.analyse(_numbered_reference_list(300))
    assert len(at_cap.references) == ra.MAX_REFERENCE_ENTRIES
    assert at_cap.truncated is False
    assert not any("参考文献条目过多" in warning for warning in at_cap.warnings)

    over = ra.analyse(_numbered_reference_list(301))
    assert len(over.references) == ra.MAX_REFERENCE_ENTRIES
    assert over.truncated is True
    assert any("参考文献条目过多" in warning for warning in over.warnings)


# --- GROBID normalisation and fallback --------------------------------------------------------

TEI_REFERENCES = b"""<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0"><text><back><div><listBibl>
  <biblStruct coords="2,100,100,200,200">
    <analytic><title>Scaling laws</title></analytic>
    <monogr><title>Tests Journal</title><imprint><date when="2020"/></imprint></monogr>
    <author><persName><forename>Jane</forename><surname>Smith</surname></persName></author>
    <idno type="DOI">10.1234/abc.1</idno>
    <note>[1]</note>
  </biblStruct>
  <biblStruct>
    <analytic><title>Data pipelines</title></analytic>
    <author><persName><forename>Alice</forename><surname>Doe</surname></persName></author>
    <imprint><date when="2019"/></imprint>
    <note>[2]</note>
  </biblStruct>
</listBibl></div></back></text></TEI>"""


def test_grobid_tei_is_normalised_without_inventing_fields():
    entries = grobid.parse_tei(TEI_REFERENCES)
    assert len(entries) == 2
    first = entries[0].to_entry()
    assert first.number == 1
    assert first.authors == ["Jane Smith"]
    assert first.title == "Scaling laws"
    assert first.venue == "Tests Journal"
    assert first.year == 2020
    assert first.doi == "10.1234/abc.1"
    assert first.doi_status == "unverified"
    assert first.page_no == 2
    assert first.evidence == []


def test_grobid_malformed_xml_is_an_error_not_a_partial_result():
    with pytest.raises(grobid.GrobidError):
        grobid.parse_tei(b"<TEI><broken>")


def test_grobid_dtd_and_entities_are_an_error_not_a_partial_result():
    payload = b'<!DOCTYPE TEI [<!ENTITY boom "x">]><TEI>&boom;</TEI>'
    with pytest.raises(grobid.GrobidError):
        grobid.parse_tei(payload)


def test_grobid_overflow_beyond_300_is_flagged_after_normalisation():
    items = "".join(
        f"<bibl><title>Title {index}</title><note>[{index + 1}]</note></bibl>"
        for index in range(grobid.MAX_GROBID_REFERENCES + 1)
    )
    payload = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<TEI xmlns="http://www.tei-c.org/ns/1.0"><text><back><div><listBibl>'
        + items
        + "</listBibl></div></back></text></TEI>"
    ).encode()
    entries = grobid.parse_tei(payload)
    assert len(entries) == grobid.MAX_GROBID_REFERENCES + 1

    result = ra.analyse(
        [B(None, 0, 1, "text_line", "Body text.")],
        [entry.to_entry() for entry in entries],
    )
    assert len(result.references) == ra.MAX_REFERENCE_ENTRIES
    assert result.truncated is True
    assert any("参考文献条目过多" in warning for warning in result.warnings)


# --- API helpers -----------------------------------------------------------------------------


def parse_with_docling(
    account: Account,
    project_id: str,
    blocks: list[dict],
    tmp_path: Path,
    settings,
    *,
    pages: int = 3,
):
    payload = {
        "result": {
            "parser": "docling",
            "parser_version": "reference fixture",
            "page_count": pages,
            "blocks": blocks,
            "warnings": [],
        }
    }
    script = tmp_path / f"references-{uuid.uuid4().hex}.py"
    script.write_text(
        "import sys\nfrom pathlib import Path\n"
        f"Path(sys.argv[2]).write_text({json.dumps(payload)!r}, encoding='utf-8')\n",
        encoding="utf-8",
    )
    settings.set(parser_default="docling", docling_python=sys.executable)
    uploaded = account.upload(project_id, text_pdf(uuid.uuid4().hex))
    assert uploaded.status_code == 202, uploaded.text
    paper = uploaded.json()
    assert Worker(commands={"docling": [sys.executable, str(script)]}).run_once() is True
    return paper, paper["current_version"]["id"]


def api_blocks() -> list[dict]:
    lines = [
        "Prior work [1] and a range [2-3] matter.",
        "Smith (2020) agrees, but an unknown [9] does not.",
        "References",
        "[1] Smith, J. Scaling laws. Tests Journal, 2020. doi:10.1234/abc.1",
        "[2] Doe, A. Data pipelines. Tests Conference, 2019.",
        "[3] Roe, B. Evaluation. Tests Press, 2021.",
        "[4] Poe, C. Unused appendix. Tests Press, 2018.",
    ]
    blocks = []
    for index, line in enumerate(lines):
        page = 1 if index < 2 else 2
        kind = "section_header" if line == "References" else "text_line"
        blocks.append(
            {
                "page_no": page,
                "kind": kind,
                "text": line,
                "bbox": None,
                "granularity": "page",
            }
        )
    return blocks


def references(account: Account, project: str, paper: str, version: str):
    return account.client.get(
        f"/api/v1/projects/{project}/papers/{paper}/versions/{version}/references"
    )


# --- API behaviour ---------------------------------------------------------------------------


def test_viewers_read_archived_projects_and_access_is_version_scoped(
    owner: Account, outsider: Account, tmp_path: Path, settings
):
    project = owner.new_project()["id"]
    paper, version = parse_with_docling(owner, project, api_blocks(), tmp_path, settings)
    paper_id = paper["id"]
    viewer = add_member(owner, "viewer")

    response = references(viewer, project, paper_id, version)
    assert response.status_code == 200, response.text
    data = response.json()
    assert response.headers["cache-control"] == "private, no-store"
    assert data["version_id"] == version
    assert data["parse_job_id"] == paper["parse_job"]["id"]
    assert data["counts"] == {
        "references": 4,
        "citations": 4,
        "matched_citations": 3,
        "unmatched_citations": 1,
        "uncited_references": 1,
    }
    assert [entry["label"] for entry in data["references"]] == ["[1]", "[2]", "[3]", "[4]"]
    assert data["references"][0]["authors"] == ["Smith, J"]
    assert data["references"][0]["title"] == "Scaling laws"
    assert data["references"][0]["evidence"][0]["page_no"] == 2
    assert data["uncited_references"] == [4]
    assert [item["raw_marker"] for item in data["unmatched_markers"]] == ["[9]"]
    assert data["generated_at"].endswith("Z") or "+00:00" in data["generated_at"]
    assert datetime.fromisoformat(data["generated_at"]).tzinfo is not None
    assert datetime.fromisoformat(data["generated_at"]).astimezone(UTC)

    assert references(outsider, project, paper_id, version).status_code == 404
    assert references(owner, project, paper_id, str(uuid.uuid4())).status_code == 404
    other = owner.new_project("Other")["id"]
    assert references(owner, other, paper_id, version).status_code == 404

    archived = owner.client.patch(
        f"/api/v1/projects/{project}",
        json={"status": "archived", "expected_version": 1},
    )
    assert archived.status_code == 200, archived.text
    assert references(owner, project, paper_id, version).status_code == 200


def test_unparsed_version_is_rejected_without_contacting_grobid(
    owner: Account, monkeypatch: pytest.MonkeyPatch, settings
):
    project = owner.new_project()["id"]
    uploaded = owner.upload(project, text_pdf("not parsed yet"))
    assert uploaded.status_code == 202
    paper = uploaded.json()
    version = paper["current_version"]["id"]
    settings.set(grobid_base_url="http://127.0.0.1:9")

    called = []
    monkeypatch.setattr(grobid, "fetch_tei", lambda *_args: called.append(True) or b"")

    response = references(owner, project, paper["id"], version)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "references_not_parsed"
    assert called == []


def test_no_references_found_is_an_explicit_state(owner: Account):
    project = owner.new_project()["id"]
    uploaded = owner.upload(project, text_pdf("No bibliography here"))
    assert uploaded.status_code == 202
    paper = uploaded.json()
    assert Worker().run_once() is True
    response = references(owner, project, paper["id"], paper["current_version"]["id"])
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["references"] == []
    assert data["citations"] == []
    assert data["empty_reason"] == "no_references"
    assert data["counts"]["references"] == 0


def test_no_text_response_still_labels_mode_and_grobid_headers(
    owner: Account, tmp_path: Path, settings
):
    project = owner.new_project()["id"]
    paper, version = parse_with_docling(owner, project, api_blocks(), tmp_path, settings)
    with get_engine().begin() as db:
        db.execute(
            delete(PaperBlock).where(PaperBlock.paper_version_id == uuid.UUID(version))
        )

    response = references(owner, project, paper["id"], version)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["empty_reason"] == "no_text"
    assert response.headers["X-References-Mode"] == "parsed_blocks"
    assert response.headers["X-References-Grobid"] in {"not_configured", "empty"}
    assert response.headers["Cache-Control"] == "private, no-store"


def test_oversized_parsed_document_is_bounded(
    owner: Account, tmp_path: Path, settings, monkeypatch: pytest.MonkeyPatch
):
    project = owner.new_project()["id"]
    paper, version = parse_with_docling(owner, project, api_blocks(), tmp_path, settings)
    monkeypatch.setattr(references_api, "MAX_BLOCKS", 1)
    response = references(owner, project, paper["id"], version)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "document_too_large"
    assert response.json()["error"]["details"]["blocks"] == 7


def test_grobid_success_is_labelled_and_failure_falls_back(
    owner: Account,
    tmp_path: Path,
    settings,
    monkeypatch: pytest.MonkeyPatch,
):
    project = owner.new_project()["id"]
    paper, version = parse_with_docling(owner, project, api_blocks(), tmp_path, settings)
    settings.set(grobid_base_url="http://127.0.0.1:9")

    monkeypatch.setattr(grobid, "fetch_tei", lambda *_args: TEI_REFERENCES)
    response = references(owner, project, paper["id"], version)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["mode"] == "grobid"
    assert data["grobid"] == {"configured": True, "status": "used", "detail": None}
    assert data["references"][0]["title"] == "Scaling laws"
    assert data["references"][0]["evidence"] == []
    assert response.headers["x-references-mode"] == "grobid"
    # The body marker [1] still comes from the parsed block and keeps its evidence.
    numeric = next(item for item in data["citations"] if item["raw_marker"] == "[1]")
    assert numeric["matched"] is True
    assert numeric["evidence"][0]["block_id"] is not None

    def broken(*_args):
        raise grobid.GrobidError("GROBID is unreachable")

    monkeypatch.setattr(grobid, "fetch_tei", broken)
    response = references(owner, project, paper["id"], version)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["mode"] == "parsed_blocks"
    assert data["grobid"]["status"] == "failed"
    assert data["references"][0]["title"] == "Scaling laws"
    assert data["references"][0]["evidence"][0]["page_no"] == 2
    assert any("GROBID 未使用" in warning for warning in data["warnings"])

    monkeypatch.setattr(grobid, "fetch_tei", lambda *_args: b"not xml at all")
    response = references(owner, project, paper["id"], version)
    assert response.status_code == 200, response.text
    assert response.json()["mode"] == "parsed_blocks"
    assert response.json()["grobid"]["status"] == "failed"
