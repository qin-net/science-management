"""Pure citation rendering checks (specs/006 sections 2 and 9, READ-10).

No database and no Pandoc: these cases pin the exact text for messy BibTeX/RIS metadata and
for the deterministic APA 7 / GB/T 7714 plain-text renderer. The API cases in
``test_citations.py`` still cover the real PostgreSQL export and the Pandoc path.
"""

import re
from dataclasses import dataclass

import pytest

from researchos.bibliography import format_bibliography_local
from researchos.citations import (
    arxiv_of,
    bibtex,
    cite_key,
    doi_of,
    export_keys,
    link,
    ris,
    split_author,
    unique_keys,
)
from researchos.errors import ApiError


@dataclass
class Paper:
    id: str = "11111111-1111-1111-1111-111111111111"
    title: str | None = None
    authors: list[str] | None = None
    year: int | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    abstract: str | None = None
    venue: str | None = None
    citation_key: str | None = None

    def __post_init__(self) -> None:
        if self.authors is None:
            self.authors = []


def paper(**overrides) -> Paper:
    return Paper(**overrides)


# --- BibTeX: authors, Unicode, missing fields and identifiers -------------------------------


def test_bibtex_keeps_corporate_authors_and_marks_et_al():
    text = bibtex(
        [
            paper(
                title="A Paper",
                authors=["World Health Organization", "others"],
                year=2024,
                arxiv_id="arXiv:2101.00001v2",
                citation_key="who2024a",
            )
        ]
    )
    assert text == (
        "@misc{who2024a,\n"
        "  title = {{A Paper}},\n"
        "  author = {World Health Organization and others},\n"
        "  year = {2024},\n"
        "  eprint = {2101.00001},\n"
        "  archiveprefix = {arXiv},\n"
        "  url = {https://arxiv.org/abs/2101.00001},\n"
        "}\n"
    )


def test_ris_keeps_chinese_and_corporate_names_and_normalizes_the_doi():
    text = ris(
        [
            paper(
                title="A Paper",
                authors=["World Health Organization", "王小明", "Ashish Vaswani", "et al."],
                doi="doi:10.1000/XYZ",
            )
        ]
    )
    assert text == (
        "TY  - GEN\r\n"
        "T1  - A Paper\r\n"
        "AU  - World Health Organization\r\n"
        "AU  - 王小明\r\n"
        "AU  - Vaswani, Ashish\r\n"
        "AU  - et al.\r\n"
        "DO  - 10.1000/xyz\r\n"
        "UR  - https://doi.org/10.1000/xyz\r\n"
        "ER  - \r\n"
    )


def test_missing_fields_are_omitted_not_guessed():
    text = bibtex([paper(title="Only a title", citation_key="anonnd")])
    assert text == "@misc{anonnd,\n  title = {{Only a title}},\n}\n"
    assert "None" not in text and "Unknown" not in text and "{}" not in text
    assert ris([paper(title="Only a title")]) == ("TY  - GEN\r\nT1  - Only a title\r\nER  - \r\n")


def test_nested_and_escaped_braces_stay_balanced():
    text = bibtex(
        [
            paper(
                title="Nested {outer {inner}} and \\{kept\\}",
                authors=["A} B"],
                citation_key="bndnested",
            )
        ]
    )
    # No raw brace from the source survives; only the wrapper and command braces remain.
    title = text.split("title = {{", 1)[1].split("}},", 1)[0]
    assert "\\textbraceleft{}" in title and "\\textbraceright{}" in title
    assert "\\textbackslash{}" in title
    assert title.count("{") == title.count("}")
    assert "author = {A\\textbraceright{} B}" in text


def test_doi_and_arxiv_identifiers_are_normalized_and_stable():
    with_prefixed = paper(doi="https://doi.org/10.1000/ABC", arxiv_id="ARXIV:2101.00001v2")
    assert doi_of(with_prefixed) == "10.1000/abc"
    assert arxiv_of(with_prefixed) == "2101.00001"
    assert link(with_prefixed) == "https://doi.org/10.1000/abc"

    invalid = paper(doi="not-a-doi", arxiv_id="arXiv:2101.00001")
    assert doi_of(invalid) is None and arxiv_of(invalid) == "2101.00001"
    assert link(invalid) == "https://arxiv.org/abs/2101.00001"
    assert "doi =" not in bibtex([paper(title="T", doi="not-a-doi", citation_key="t")])


def test_csl_reference_metadata_is_normalized_without_pandoc():
    from researchos.bibliography import _reference

    reference = _reference(
        paper(
            title="T",
            authors=["World Health Organization", "et al."],
            doi="https://doi.org/10.1000/ABC",
            arxiv_id="arXiv:2101.00001",
            venue="NeurIPS",
        )
    )
    assert reference["DOI"] == "10.1000/abc"
    assert reference["URL"] == "https://doi.org/10.1000/abc"
    assert reference["container-title"] == "NeurIPS"
    assert reference["author"] == [{"literal": "World Health Organization"}]
    assert "number" not in reference  # a DOI wins over the arXiv preprint identifier


def test_duplicate_and_legacy_keys_are_made_unique_deterministically():
    duplicates = [
        paper(title="Same", authors=["A A"], year=2000, citation_key="dup"),
        paper(title="Same", authors=["A A"], year=2000, citation_key="dup"),
        paper(title="Same", authors=["A A"], year=2000, citation_key="bad key!"),
    ]
    assert export_keys(duplicates) == ["dup", "dupa", "bad_key_"]
    assert [line for line in bibtex(duplicates).splitlines() if line.startswith("@misc")] == [
        "@misc{dup,",
        "@misc{dupa,",
        "@misc{bad_key_,",
    ]
    # Same data, same keys.
    assert export_keys(duplicates) == ["dup", "dupa", "bad_key_"]


# --- READ-10 remainder: entry types from the stored venue ----------------------------------


@pytest.mark.parametrize(
    ("venue", "bibtex_type", "ris_type"),
    [
        ("Journal of Machine Learning Research", "article", "JOUR"),
        ("IEEE Transactions on Pattern Analysis", "article", "JOUR"),
        ("Proceedings of the National Academy of Sciences", "article", "JOUR"),
        ("Proceedings of the IEEE", "article", "JOUR"),
        ("Proceedings of the 2024 Conference on Learning", "inproceedings", "CPAPER"),
        ("Workshop on Code Generation", "inproceedings", "CPAPER"),
        ("Handbook of Reinforcement Learning", "book", "BOOK"),
        ("A Booktitle That Names A Book", "book", "BOOK"),
        ("NeurIPS", "misc", "GEN"),
        ("Nature", "misc", "GEN"),
        (None, "misc", "GEN"),
        ("", "misc", "GEN"),
        ("   ", "misc", "GEN"),
    ],
)
def test_entry_types_are_inferred_only_from_recognised_venue_words(
    venue: str | None, bibtex_type: str, ris_type: str
):
    item = paper(title="A Paper", venue=venue, citation_key="k")
    assert bibtex([item]).startswith(f"@{bibtex_type}{{k,\n")
    assert ris([item]).startswith(f"TY  - {ris_type}\r\n")


@pytest.mark.parametrize(
    ("venue", "bibtex_type", "ris_type"),
    [
        ("计算机学报", "article", "JOUR"),
        ("全国人工智能会议", "inproceedings", "CPAPER"),
        ("研究方法专著", "book", "BOOK"),
    ],
)
def test_chinese_venue_markers_select_the_same_entry_types(
    venue: str, bibtex_type: str, ris_type: str
):
    item = paper(title="中文论文", venue=venue, citation_key="k")
    assert bibtex([item]).startswith(f"@{bibtex_type}{{k,\n")
    assert ris([item]).startswith(f"TY  - {ris_type}\r\n")


def test_entry_type_does_not_change_keys_field_order_or_escaping():
    item = paper(
        title="A {Paper}",
        authors=["Ada Lovelace"],
        year=2020,
        doi="https://doi.org/10.1000/ABC",
        venue="Journal of Testing",
    )
    text = bibtex([item])
    assert text.splitlines()[0] == "@article{lovelace2020paper,"
    assert re.findall(r"^  ([a-z]+) = ", text, re.MULTILINE) == [
        "title",
        "author",
        "year",
        "howpublished",
        "doi",
        "url",
    ]
    assert "title = {{A \\textbraceleft{}Paper\\textbraceright{}}}" in text
    assert "author = {Ada Lovelace}" in text
    assert "howpublished = {Journal of Testing}" in text
    assert "doi = {10.1000/abc}" in text
    assert ris([item]).startswith(
        "TY  - JOUR\r\nT1  - A {Paper}\r\nAU  - Lovelace, Ada\r\nPY  - 2020\r\n"
    )


def test_split_author_keeps_chinese_and_corporate_names_whole():
    assert split_author("王小明") is None
    assert split_author("World Health Organization") is None
    assert split_author("ACM SIGCOMM") is None
    assert split_author("et al.") is None
    assert split_author("Vaswani, Ashish") == ("Vaswani", "Ashish")
    assert split_author("Ada Lovelace") == ("Lovelace", "Ada")


def test_cite_keys_ignore_author_markers_and_keep_non_latin_names_stable():
    assert cite_key(paper(title="Deep Learning", authors=["others"], year=2015)) == ("anon2015deep")
    assert cite_key(paper(title="数据", authors=["李雷"], year=2002)) == "anon2002paper"
    keys = unique_keys(
        [
            paper(title="Deep Learning", authors=["Yann LeCun"], year=2015),
            paper(title="Deep Learning", authors=["Yann LeCun"], year=2015),
        ]
    )
    assert keys == ["lecun2015deep", "lecun2015deepa"]


# --- APA 7 and GB/T 7714: exact plain text without Pandoc ---------------------------------


def _bibliography_papers() -> list[Paper]:
    return [
        paper(
            title="Attention Is All You Need",
            authors=["Ashish Vaswani", "Noam Shazeer", "Niki Parmar"],
            year=2017,
            doi="10.5555/3295222.3295349",
            arxiv_id="1706.03762",
            venue="NeurIPS",
        ),
        paper(title="中文书目", authors=["王小明"], year=2025),
        paper(title="Only a title"),
    ]


def test_apa7_exact_output_sorts_and_handles_chinese_and_missing_fields():
    assert format_bibliography_local(_bibliography_papers(), "apa") == (
        "(n.d.). Only a title.\n"
        "Vaswani, A., Shazeer, N., & Parmar, N. (2017). Attention Is All You Need. "
        "NeurIPS. https://doi.org/10.5555/3295222.3295349\n"
        "王小明. (2025). 中文书目.\n"
    )


def test_gbt7714_2015_exact_output_keeps_input_order_and_missing_fields():
    assert format_bibliography_local(_bibliography_papers(), "gbt7714-2015") == (
        "[1] VASWANI A, SHAZEER N, PARMAR N. Attention Is All You Need[Z/OL]. "
        "NeurIPS, 2017. DOI: 10.5555/3295222.3295349.\n"
        "[2] 王小明. 中文书目[Z]. 2025.\n"
        "[3] Only a title[Z].\n"
    )


def test_gbt7714_2025_exact_output_uses_the_2025_punctuation_and_doi_url():
    assert format_bibliography_local(_bibliography_papers(), "gbt7714-2025") == (
        "[1] Vaswani A，Shazeer N，Parmar N. Attention Is All You Need[Z/OL]. "
        "NeurIPS，2017. https://doi.org/10.5555/3295222.3295349.\n"
        "[2] 王小明. 中文书目[Z]. 2025.\n"
        "[3] Only a title[Z].\n"
    )


def test_gbt7714_truncates_four_or_more_authors_to_et_al():
    papers = [paper(title="T", authors=["A One", "B Two", "C Three", "D Four"], year=2020)]
    assert format_bibliography_local(papers, "gbt7714-2015") == (
        "[1] ONE A, TWO B, THREE C, et al. T[Z]. 2020.\n"
    )
    assert format_bibliography_local(papers, "gbt7714-2025") == (
        "[1] One A，Two B，Three C，等. T[Z]. 2020.\n"
    )


def test_apa7_preprint_and_missing_author_follow_the_style():
    assert format_bibliography_local(
        [
            paper(title="Only a title"),
            paper(title="Preprint", authors=["Ada Lovelace"], arxiv_id="2101.00001"),
        ],
        "apa",
    ) == (
        "Lovelace, A. (n.d.). Preprint. https://arxiv.org/abs/2101.00001\n(n.d.). Only a title.\n"
    )


def test_local_renderer_is_deterministic_and_rejects_unknown_styles():
    papers = _bibliography_papers()
    for style in ("apa", "gbt7714-2015", "gbt7714-2025"):
        assert format_bibliography_local(papers, style) == format_bibliography_local(papers, style)
    with pytest.raises(ApiError) as raised:
        format_bibliography_local(papers, "mla")
    assert raised.value.status == 422
