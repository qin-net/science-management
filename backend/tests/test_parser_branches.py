"""Branch coverage for the two parser modules, using crafted inputs and local PDF bytes.

No database fixtures and no network: PDFium cases use ``tests.pdf_samples`` output, and the
literature cases call pure functions on literal JSON payloads.
"""

import json
from types import SimpleNamespace

import pypdfium2 as pdfium
import pytest

from researchos.literature import parsers
from researchos.literature.types import BadResponse
from researchos.parsers import pdfium_parser as pp
from tests.pdf_samples import heading_pdf, single_page_pdf, two_column_headings_pdf

# --- pdfium_parser: pure character and heading cues ------------------------------------------


def test_char_rejects_null_and_out_of_range_code_points():
    assert pp._char(0) == ""
    assert pp._char(ord("A")) == "A"
    assert pp._char(pp.MAX_CODE_POINT + 1) == pp.REPLACEMENT


def test_heading_and_equation_cues_take_their_rejecting_branches():
    # body_size <= 0, empty text, and the 160-character cap reject immediately.
    assert pp._is_heading_candidate("Heading", 16, 0, True) is False
    assert pp._is_heading_candidate("   ", 16, 10, True) is False
    assert pp._is_heading_candidate("H" * (pp.MAX_HEADING_CHARS + 1), 16, 10, True) is False
    # A regular-weight line only slightly larger than body text is not trusted.
    assert pp._is_heading_candidate("A plain sentence", 12, 10, False) is False
    # No alphabetic character, a caption/page number, and terminal punctuation are rejected.
    assert pp._is_heading_candidate("12345", 16, 10, True) is False
    assert pp._is_heading_candidate("Figure 12: Caption", 16, 10, True) is False
    assert pp._is_heading_candidate("Results.", 16, 10, True) is False
    # Numbered and all-caps lines qualify without bold at the smaller ratio.
    assert pp._is_heading_candidate("1 Methods", 16, 10, False) is True
    assert pp._is_heading_candidate("INTRODUCTION", 12, 10, False) is True
    # Equation and author lines have their own cues.
    assert pp._looks_like_equation("No mathematical symbol here") is False
    assert pp._looks_like_equation("x = y") is True
    assert pp._looks_like_equation("accuracy = high") is False  # two long words: prose
    assert pp._looks_like_author_line("Department of Physics") is True
    assert pp._looks_like_author_line("Alice, Bob, Carol") is True
    assert pp._looks_like_author_line("Alice, Bob") is False


def test_repeated_heading_keys_cluster_only_at_a_stable_position():
    def line(text, top, left=0.1):
        return (text, [left, top, left + 0.2, top + 0.04], 16.0, True)

    pages = [
        [line("1 Methods", 0.05, 0.10), line("2 Results", 0.20, 0.10)],
        [line("1  Methods", 0.055, 0.10), line("2 Results", 0.40, 0.10)],
        [line("1 Methods", 0.06, 0.11), line("2 Results", 0.60, 0.10)],
    ]
    # "1 Methods" repeats near the same top-left on three pages; "2 Results" does not.
    assert pp._repeated_heading_keys(pages, 10.0) == {"1 methods"}


def test_outline_title_keys_drop_leading_section_numbers():
    assert pp._normalized_title("  Attention   Is All ") == "attention is all"
    assert pp._outline_title_key("1 Introduction") == "introduction"
    assert pp._outline_title_key("2.1 Methods") == "methods"
    assert pp._outline_title_key("一、引言") == "引言"
    assert pp._outline_title_key("No number here") == "no number here"


# --- pdfium_parser: outline and profile ------------------------------------------------------


def _bookmark(title, index):
    dest = None if index is None else SimpleNamespace(get_index=lambda: index)
    return SimpleNamespace(get_title=lambda: title, get_dest=lambda: dest)


def _outline_pdf(bookmarks, *, damaged=False):
    def get_toc(max_depth=15):
        assert max_depth == 15
        if damaged:
            raise RuntimeError("damaged outline")
        return bookmarks

    return SimpleNamespace(get_toc=get_toc)


def test_outline_entries_filter_dedupe_and_survive_a_damaged_outline():
    pdf = _outline_pdf(
        [
            _bookmark("1 Introduction", 0),
            _bookmark("1  INTRODUCTION", 0),  # same normalized title and page
            _bookmark("2 Methods", 1),
            _bookmark("", 2),  # no title
            _bookmark("No destination", None),  # no destination
            _bookmark("Out of range", 9),  # page is not in this document
        ]
    )
    assert pp._outline_entries(pdf, 3) == {0: ["1 Introduction"], 1: ["2 Methods"]}
    assert pp._outline_entries(_outline_pdf([], damaged=True), 3) == {}


def test_outline_entries_stop_at_the_entry_cap(monkeypatch):
    monkeypatch.setattr(pp, "MAX_OUTLINE_ENTRIES", 1)
    pdf = _outline_pdf([_bookmark("One", 0), _bookmark("Two", 1)])
    assert pp._outline_entries(pdf, 3) == {0: ["One"]}


def test_document_profile_stops_storing_lines_at_the_cap(monkeypatch, tmp_path):
    monkeypatch.setattr(pp, "MAX_PROFILE_LINES", 1)
    path = tmp_path / "profile.pdf"
    path.write_bytes(heading_pdf())
    pdf = pdfium.PdfDocument(str(path))
    try:
        body_size, repeated = pp._document_profile(pdf)
    finally:
        pdf.close()
    assert body_size > 0
    assert repeated == set()


# --- pdfium_parser: line reconstruction, captions and attachment -----------------------------


def test_page_lines_splits_printed_lines_and_wide_column_jumps(tmp_path):
    path = tmp_path / "columns.pdf"
    path.write_bytes(two_column_headings_pdf())
    pdf = pdfium.PdfDocument(str(path))
    try:
        textpage = pdf[0].get_textpage()
        try:
            lines = pp._page_lines(textpage)
        finally:
            textpage.close()
    finally:
        pdf.close()
    texts = [line[0] for line in lines]
    assert "RUNNING HEADER" in texts
    assert "1 Introduction" in texts and "2 Background" in texts
    # Two columns on one baseline must not merge into a single line.
    assert not any("Introduction" in text and "Background" in text for text in texts)


def test_page_lines_skips_a_zero_code_point(monkeypatch, tmp_path):
    original = pp.raw.FPDFText_GetUnicode

    def patched(textpage, index):
        return 0 if index == 1 else original(textpage, index)

    monkeypatch.setattr(pp.raw, "FPDFText_GetUnicode", patched)
    path = tmp_path / "zero.pdf"
    path.write_bytes(single_page_pdf("AB"))
    pdf = pdfium.PdfDocument(str(path))
    try:
        textpage = pdf[0].get_textpage()
        try:
            lines = pp._page_lines(textpage)
        finally:
            textpage.close()
    finally:
        pdf.close()
    assert [line[0] for line in lines] == ["A"]


def test_captions_continue_wrapped_text_and_classify_tables():
    located = [
        ("Figure 1: Blue", [0.1, 0.10, 0.4, 0.15]),
        ("caption continues", [0.1, 0.16, 0.4, 0.21]),
        ("Table 2: Data", [0.1, 0.50, 0.4, 0.55]),
        ("Figure 2: Next", [0.1, 0.80, 0.4, 0.85]),
    ]
    captions = pp._captions(located)
    assert [caption["kind"] for caption in captions] == ["figure", "table", "figure"]
    assert [caption["label"] for caption in captions] == ["Figure 1", "Table 2", "Figure 2"]
    assert captions[0]["caption"] == "Figure 1: Blue caption continues"
    assert captions[1]["number"] == 2


# --- literature/parsers: OpenAlex and Crossref ------------------------------------------------


def test_abstract_inverted_index_ignores_non_list_positions_and_out_of_range_places():
    index = {"hello": [0], "bad": 5, "world": [1, "x"], "ignored": [100_000]}
    assert parsers._abstract_from_index(index) == "hello world"
    assert parsers._abstract_from_index(None) is None


def test_openalex_work_skips_non_dict_authorships_and_detects_an_arxiv_location():
    body = json.dumps(
        {
            "id": "https://openalex.org/W123",
            "title": "A work",
            "publication_year": 2020,
            "authorships": [
                "junk",
                {"author": {"display_name": "Ada"}},
                {"raw_author_name": "Bob"},
                {"author": {"display_name": ""}},
            ],
            "locations": [
                "junk",
                {"landing_page_url": "https://arxiv.org/abs/1706.03762"},
            ],
            "primary_location": {"source": {"display_name": "A Venue"}},
            "open_access": {"oa_url": "https://example.org/oa"},
            "cited_by_count": 5,
            "abstract_inverted_index": {"a": [0], "b": 3},
        }
    ).encode()
    record = parsers.parse_openalex_work(body)
    assert record.authors == ["Ada", "Bob"]
    assert record.arxiv_id == "1706.03762"
    assert record.venue == "A Venue"
    assert record.citations == 5
    assert record.abstract == "a"
    assert record.open_access_url == "https://example.org/oa"


def test_crossref_skips_non_dict_authors_and_falls_back_to_a_later_year():
    body = json.dumps(
        {
            "message": {
                "DOI": "10.1234/ABC",
                "title": ["A title"],
                "author": ["junk", {"given": "Ada", "family": "Lovelace"}, {"name": "Bob"}],
                "issued": {"date-parts": [[None]]},
                "published": {"date-parts": [[2020]]},
                "container-title": ["A Venue"],
                "is-referenced-by-count": 3,
                "URL": "https://example.org/work",
            }
        }
    ).encode()
    record = parsers.parse_crossref_work(body)
    assert record.authors == ["Ada Lovelace", "Bob"]
    assert record.year == 2020
    assert record.doi == "10.1234/abc"
    assert record.venue == "A Venue"
    assert record.citations == 3


# --- literature/parsers: PubMed and DBLP -----------------------------------------------------


def test_pubmed_esearch_rejects_error_documents_invalid_ids_and_inconsistent_counts():
    with pytest.raises(BadResponse, match="did not return search results"):
        parsers.parse_pubmed_ids(b'{"esearchresult": {"error": "boom"}}', 10)
    with pytest.raises(BadResponse, match="did not return search results"):
        parsers.parse_pubmed_ids(b'{"esearchresult": []}', 10)
    with pytest.raises(BadResponse, match="invalid PMIDs or result count"):
        parsers.parse_pubmed_ids(b'{"esearchresult": {"idlist": ["0"], "count": "1"}}', 10)
    with pytest.raises(BadResponse, match="inconsistent result count"):
        parsers.parse_pubmed_ids(b'{"esearchresult": {"idlist": ["1", "2"], "count": "1"}}', 10)
    ids, total = parsers.parse_pubmed_ids(
        b'{"esearchresult": {"idlist": ["2", "1", "2"], "count": "2"}}', 10
    )
    assert ids == ["2", "1"] and total == 2


def test_pubmed_summaries_reject_bad_envelopes_and_empty_results_for_requested_ids():
    with pytest.raises(BadResponse, match="did not return document summaries"):
        parsers.parse_pubmed_summaries(b'{"result": {"uids": "not a list"}}', ["1"])
    with pytest.raises(BadResponse, match="no summaries for the requested PMIDs"):
        parsers.parse_pubmed_summaries(b'{"result": {"uids": ["1"], "1": {"error": "x"}}}', ["1"])


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (b'{"result": []}', "no search result"),
        (b'{"result": {"status": {"@code": "500"}}}', "reported a search error"),
        (b'{"result": {"status": {"@code": "200"}}}', "no publication hits"),
        (b'{"result": {"hits": {"@total": "x"}}}', "invalid hit count"),
        (b'{"result": {"hits": {"@total": "9999999999"}}}', "invalid hit count"),
        (b'{"result": {"hits": {"@total": "1", "hit": "junk"}}}', "no publication list"),
        (b'{"result": {"hits": {"@total": "1", "hit": [{"info": "junk"}]}}}', "no usable"),
    ],
)
def test_dblp_search_rejects_each_unusable_shape(body, message):
    with pytest.raises(BadResponse, match=message):
        parsers.parse_dblp_search(body, 10)


# --- literature/parsers: citation and related-research views ---------------------------------


def test_openalex_identifier_helpers_reject_bad_shapes_and_dedupe():
    assert parsers._openalex_work_id(None) is None
    assert parsers._openalex_work_id("W0") is None
    assert parsers._openalex_work_id("https://openalex.org/W123") == "W123"
    assert parsers._openalex_reference_ids({"referenced_works": "junk"}, "W1") is None
    assert parsers._openalex_reference_ids(
        {"referenced_works": ["W1", "W2", "https://openalex.org/W3", "bad", "W2"]}, "W1"
    ) == ["W2", "W3"]
    assert parsers._openalex_entity_id(5, parsers._OPENALEX_AUTHOR_ID) is None
    assert parsers._openalex_entity_id("A0", parsers._OPENALEX_AUTHOR_ID) is None
    assert (
        parsers._openalex_entity_id("https://openalex.org/A123", parsers._OPENALEX_AUTHOR_ID)
        == "A123"
    )


def test_citation_records_require_an_id_and_citation_works_skip_unusable_items():
    assert parsers._openalex_citation_record({"title": "no id"}) is None
    with pytest.raises(BadResponse, match="invalid work identifier"):
        parsers.parse_citation_lookup(b'{"id": "not-an-id"}', "10.1234/abc")
    with pytest.raises(BadResponse, match="invalid citation result list"):
        parsers.parse_citation_works(b'{"results": "junk"}', 10, cited_id=None)

    body = json.dumps(
        {
            "results": [
                "junk",
                {"id": "W1", "title": "First"},
                {"id": "W1", "title": "Duplicate"},
                {"id": "W2", "title": "Second", "referenced_works": ["W9"]},
            ],
            "meta": {"count": 0},
        }
    ).encode()
    records, total = parsers.parse_citation_works(body, 10, cited_id="W9")
    assert [record.openalex_id for record in records] == ["W2"]
    assert records[0].title == "Second"
    assert total == 1


def test_citation_lookup_accepts_a_location_alias_and_attaches_references():
    body = json.dumps(
        {
            "id": "https://openalex.org/W123",
            "doi": "https://doi.org/10.1234/abc",
            "title": "A work",
            "locations": [{"doi": "https://doi.org/10.5678/other"}, "junk"],
            "referenced_works": ["W9"],
            "referenced_works_count": 0,
        }
    ).encode()
    (record,), total = parsers.parse_citation_lookup(body, "10.5678/other")
    assert record.openalex_id == "W123"
    assert record.referenced_work_ids == ["W9"]
    assert total == 1


def test_related_record_handles_each_authorship_shape_and_topic():
    item = {
        "id": "https://openalex.org/W123",
        "title": "A work",
        "authorships": [
            "junk",
            {"author": "junk"},
            {"author": {"id": "https://openalex.org/A1", "display_name": "Ada"}},
            {"author": {"id": "A2"}, "raw_author_name": "Bob"},
        ],
        "primary_location": {"source": {"display_name": "A Venue"}},
        "primary_topic": {"id": "https://openalex.org/T9", "display_name": "A Topic"},
        "publication_year": 2020,
        "doi": "https://doi.org/10.1234/abc",
        "cited_by_count": 7,
    }
    record = parsers._openalex_related_record(item)
    assert record.authors == ["Ada", "Bob"]
    assert record.author_ids == ["A1", "A2"]
    assert record.author_id_names == ["Ada", "Bob"]
    assert record.primary_topic_id == "T9"
    assert record.primary_topic_name == "A Topic"
    assert record.venue == "A Venue"
    assert record.citations == 7
    assert parsers._openalex_related_record({"title": "no id"}) is None


def test_related_root_and_works_reject_mismatches_and_unusable_lists():
    with pytest.raises(BadResponse, match="invalid work identifier"):
        parsers.parse_related_root(b'{"title": "no id"}')
    work = json.dumps({"id": "W123", "doi": "https://doi.org/10.1234/abc"}).encode()
    with pytest.raises(BadResponse, match="does not match the requested ID"):
        parsers.parse_related_root(work, openalex_id="W999")
    with pytest.raises(BadResponse, match="does not match the requested DOI"):
        parsers.parse_related_root(work, doi="10.9999/other")
    with pytest.raises(BadResponse, match="invalid related result list"):
        parsers.parse_related_works(b'{"results": "junk"}', 10)

    body = json.dumps(
        {
            "results": ["junk", {"id": "W1", "title": "First"}, {"id": "W1", "title": "Same ID"}],
            "meta": {"count": 0},
        }
    ).encode()
    records, total = parsers.parse_related_works(body, 10)
    assert [record.openalex_id for record in records] == ["W1"]
    assert records[0].title == "First"
    assert total == 1
