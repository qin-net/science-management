"""BibTeX and RIS text for papers (specs/006-p0-citation-export.md).

Only fields that exist are written; nothing is guessed. The one coarse classification is the
entry type: a stored venue that names a journal, conference or book selects the matching
BibTeX/RIS type, and every unrecognised venue keeps the generic `@misc` / `GEN`. Every piece of
third-party text goes through `_flat` and, for BibTeX, `_tex`, so it cannot end a record or
start a new one.
"""

import re
import unicodedata
from collections.abc import Sequence
from typing import Protocol
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos.errors import ApiError
from researchos.literature.ids import normalize_arxiv_id, normalize_doi
from researchos.models import Paper, Project

BIBTEX_TYPE = "application/x-bibtex; charset=utf-8"
RIS_TYPE = "application/x-research-info-systems; charset=utf-8"

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_SPACE = re.compile(r"\s+")
_TEX = {
    "\\": "\\textbackslash{}",
    "{": "\\textbraceleft{}",
    "}": "\\textbraceright{}",
    "^": "\\textasciicircum{}",
    "~": "\\textasciitilde{}",
    "&": "\\&",
    "%": "\\%",
    "$": "\\$",
    "#": "\\#",
    "_": "\\_",
}
_TEX_RE = re.compile("[" + re.escape("".join(_TEX)) + "]")
_UNSAFE_IN_BIBTEX_DOI = re.compile(r"[{}\\]")
_SIMPLE_AUTHOR = re.compile(r"[A-Za-z][A-Za-z.'’-]* [A-Za-z][A-Za-z.'’-]*")
_CJK = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
_KEY_UNSAFE = re.compile(r"[^A-Za-z0-9_-]")
# Venue words that identify a container kind. Matching is whole-word and case-insensitive, so
# "Journal of X" is a journal while "Journalism Review" is not. Order is journal, conference,
# then book; a venue naming none of them stays generic instead of being guessed from its shape.
_JOURNAL_VENUE = re.compile(
    r"\b(?:journals?|transactions?|letters?|annals?|archives?|bulletins?|reviews?"
    r"|magazines?|quarterly)\b"
)
# "Proceedings of ..." is usually a conference, but a few such titles are journals. These
# exact phrases are checked first so PNAS and the like are not misclassified by "proceedings".
_JOURNAL_PROCEEDINGS = re.compile(
    r"\bproceedings of (?:the )?(?:national academy of sciences|ieee|american mathematical"
    r" society|royal society)\b"
)
_CONFERENCE_VENUE = re.compile(
    r"\b(?:conferences?|proceedings?|proc\.?|workshops?|symposi(?:um|a)"
    r"|colloqui(?:um|a)|congress(?:es)?)\b"
)
_BOOK_VENUE = re.compile(
    r"\b(?:books?|booktitles?|handbooks?|monographs?|encyclopedias?"
    r"|dictionar(?:y|ies)|textbooks?)\b"
)
# The same markers in Chinese, where word boundaries do not apply.
_JOURNAL_VENUE_CJK = ("期刊", "学报", "杂志", "会刊")
_CONFERENCE_VENUE_CJK = ("会议", "研讨会", "论文集", "年会")
_BOOK_VENUE_CJK = ("专著", "图书", "书籍", "手册", "百科全书")
_RIS_TYPE = {"article": "JOUR", "inproceedings": "CPAPER", "book": "BOOK", "misc": "GEN"}
# `and others` is BibTeX's own marker; the other spellings are what real metadata carries.
_AUTHOR_MARKERS = {"others", "et al", "et al.", "等"}
# A two-word value such as "ACM SIGCOMM" is an organisation, not "SIGCOMM, ACM".
_CORPORATE_WORDS = frozenset(
    {
        "academy",
        "academies",
        "agency",
        "association",
        "board",
        "bureau",
        "center",
        "centre",
        "college",
        "committee",
        "commission",
        "consortium",
        "corporation",
        "council",
        "department",
        "foundation",
        "group",
        "inc",
        "institute",
        "institution",
        "laboratory",
        "labs",
        "ltd",
        "ministry",
        "organization",
        "organisation",
        "school",
        "society",
        "team",
        "union",
        "university",
    }
)


class Citable(Protocol):
    title: str | None
    authors: list[str]
    year: int | None
    doi: str | None
    arxiv_id: str | None
    abstract: str | None
    venue: str | None
    citation_key: str | None


def _flat(value: str) -> str:
    """One line: controls dropped, every run of whitespace (newlines included) a single space."""
    return _SPACE.sub(" ", _CONTROL.sub("", value)).strip()


def is_author_marker(value: str) -> bool:
    """`others`, `et al.` and the Chinese `等` are markers, not a person's name."""
    return _flat(value).casefold() in _AUTHOR_MARKERS


def has_cjk(value: str) -> bool:
    return bool(_CJK.search(value))


def _looks_corporate(value: str) -> bool:
    """Two-word organisation names would otherwise be split backwards into given/family."""
    words = re.findall(r"[A-Za-z][A-Za-z.&'-]*", value)
    if not words:
        return False
    if any(word.rstrip(".").casefold() in _CORPORATE_WORDS for word in words):
        return True
    # "ACM SIGCOMM", "WHO", "CERN": an all-capitals pair is not a personal name.
    return len(words) >= 2 and all(len(word) >= 2 and word.isupper() for word in words)


def split_author(value: str) -> tuple[str, str] | None:
    """Return family and given names for explicit or simple Latin two-part names.

    Chinese names, corporate authors, all-capital acronyms and author markers are deliberately
    not split: RIS and CSL then keep the original spelling instead of inventing a given name.
    """
    value = _flat(value)
    if not value or is_author_marker(value) or has_cjk(value):
        return None
    family, comma, given = value.partition(",")
    if comma:
        family, given = family.strip(), given.strip()
        if not family or not given or _looks_corporate(family):
            return None
        return family, given
    folded = "".join(
        char for char in unicodedata.normalize("NFKD", value) if not unicodedata.combining(char)
    )
    if _SIMPLE_AUTHOR.fullmatch(folded) and not _looks_corporate(value):
        given, family = value.split(" ")
        return family, given
    return None


def _tex(value: str) -> str:
    return _TEX_RE.sub(lambda match: _TEX[match.group()], _flat(value))


def _ascii(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", folded.lower())


def _surname(author: str) -> str:
    author = _flat(author)
    if not author or is_author_marker(author):
        return "anon"
    name = author.split(",")[0] if "," in author else (author.split(" ")[-1] if author else "")
    return _ascii(name) or "anon"


def _real_authors(authors: Sequence[str]) -> list[str]:
    """Named people/organisations in order, with trailing `others`/`et al.` markers removed."""
    return [a for a in authors if _flat(a) and not is_author_marker(a)]


def cite_key(paper: Citable) -> str:
    authors = _real_authors(paper.authors)
    first = _surname(authors[0]) if authors else "anon"
    year = str(paper.year) if paper.year is not None else "nd"
    word = next((w for w in re.findall(r"[^\W_]{3,}", _flat(paper.title or "")) if _ascii(w)), "")
    return f"{first}{_ascii(year) or 'nd'}{_ascii(word) or 'paper'}"


def _letters(n: int) -> str:
    """1 -> a, 26 -> z, 27 -> aa."""
    out = ""
    while n:
        n, rest = divmod(n - 1, 26)
        out = chr(ord("a") + rest) + out
    return out


def _suffixed(base: str, n: int) -> str:
    suffix = _letters(n)
    return base[: 96 - len(suffix)] + suffix


def _safe_key(value: str) -> str:
    """Make a persisted/legacy key legal for BibTeX without changing an already-valid one."""
    key = _KEY_UNSAFE.sub("_", _flat(value))[:96]
    if not key:
        return "paper"
    if not key[0].isalnum():
        key = ("k" + key)[:96]
    return key


def export_keys(papers: Sequence[Citable]) -> list[str]:
    """Keys for one export: valid, stable for valid data and unique even with legacy duplicates."""
    used: set[str] = set()
    keys: list[str] = []
    for paper in papers:
        base = _safe_key(paper.citation_key or cite_key(paper))
        key = base
        suffix = 0
        while key in used:
            suffix += 1
            key = _suffixed(base, suffix)
        used.add(key)
        keys.append(key)
    return keys


def unique_keys(papers: Sequence[Citable]) -> list[str]:
    """Same data, same keys: repeats get a, b, c... in export order, and no key is used twice."""
    used: set[str] = set()
    repeats: dict[str, int] = {}
    keys = []
    for paper in papers:
        base = cite_key(paper)[:96]
        n = repeats.get(base, 0)
        key = _suffixed(base, n)
        while key in used:
            n += 1
            key = _suffixed(base, n)
        repeats[base] = n + 1
        used.add(key)
        keys.append(key)
    return keys


def assign_key(db: Session, paper: Paper, requested: str | None = None) -> None:
    """Reserve one project-local key in the same transaction as its metadata."""
    if requested is None and (paper.citation_key or not (paper.title or "").strip()):
        return
    base = requested or cite_key(paper)[:96]
    with db.no_autoflush:
        db.execute(
            select(Project.id).where(Project.id == paper.project_id).with_for_update(key_share=True)
        ).scalar_one()
        used = set(
            db.scalars(
                select(Paper.citation_key).where(
                    Paper.project_id == paper.project_id, Paper.citation_key.startswith(base[:80])
                )
            )
        )
    if requested is not None and requested != paper.citation_key and requested in used:
        raise ApiError(409, "duplicate_citation_key", "citation key already used in this project")
    key = base
    suffix = 0
    while requested is None and key in used:
        suffix += 1
        key = _suffixed(base, suffix)
    paper.citation_key = key


def doi_of(paper: Citable) -> str | None:
    """The stored DOI normalised to the bare lower-case form, or None when it is not a DOI."""
    raw = _flat(paper.doi or "")
    return normalize_doi(raw) if raw else None


def arxiv_of(paper: Citable) -> str | None:
    raw = _flat(paper.arxiv_id or "")
    return normalize_arxiv_id(raw) if raw else None


def link(paper: Citable) -> str | None:
    """Built only from validated identifiers, never from a URL a source supplied."""
    if doi := doi_of(paper):
        return "https://doi.org/" + quote(doi, safe="/()-._~:")
    if arxiv := arxiv_of(paper):
        return "https://arxiv.org/abs/" + quote(arxiv, safe="/.-_")
    return None


def entry_type(paper: Citable) -> str:
    """The BibTeX entry type a stored venue justifies; an unknown or missing venue is `misc`.

    There is no explicit publication-type column, so this is the only inference the export
    makes. It is deliberately word-based: `NeurIPS` or `Nature` are real venues but do not say
    whether they are journals or conferences, so they stay generic rather than being guessed.
    """
    venue = _flat(paper.venue or "").casefold()
    if not venue:
        return "misc"
    if (
        _JOURNAL_PROCEEDINGS.search(venue)
        or _JOURNAL_VENUE.search(venue)
        or any(word in venue for word in _JOURNAL_VENUE_CJK)
    ):
        return "article"
    if _CONFERENCE_VENUE.search(venue) or any(word in venue for word in _CONFERENCE_VENUE_CJK):
        return "inproceedings"
    if _BOOK_VENUE.search(venue) or any(word in venue for word in _BOOK_VENUE_CJK):
        return "book"
    return "misc"


def _bibtex_authors(authors: Sequence[str]) -> str:
    """`and others` is a marker, not an author called "others"; `et al.` is normalised to it."""
    names: list[str] = []
    marker = False
    for raw in authors:
        name = _flat(raw)
        if not name:
            continue
        if is_author_marker(name):
            marker = True
            break
        names.append(_tex(name))
    if not names:
        return ""
    return " and ".join(names + (["others"] if marker else []))


def bibtex(papers: Sequence[Paper]) -> str:
    entries = []
    keys = export_keys(papers)
    for paper, key in zip(papers, keys, strict=True):
        fields: list[tuple[str, str]] = []
        fields.append(("title", "{" + _tex(paper.title or "") + "}"))
        if authors := _bibtex_authors(paper.authors):
            fields.append(("author", authors))
        if paper.year is not None:
            fields.append(("year", str(paper.year)))
        if paper.venue and _flat(paper.venue):
            fields.append(("howpublished", _tex(paper.venue)))
        doi = doi_of(paper)
        if doi and not _UNSAFE_IN_BIBTEX_DOI.search(doi):
            fields.append(("doi", doi))
        if arxiv := arxiv_of(paper):
            fields.append(("eprint", arxiv))
            fields.append(("archiveprefix", "arXiv"))
        if url := link(paper):
            fields.append(("url", url))
        if paper.abstract and _flat(paper.abstract):
            fields.append(("abstract", _tex(paper.abstract)))
        body = "".join(f"  {name} = {{{value}}},\n" for name, value in fields)
        entries.append(f"@{entry_type(paper)}{{{key},\n{body}}}\n")
    return "\n".join(entries)


def ris(papers: Sequence[Citable]) -> str:
    lines: list[str] = []
    for paper in papers:
        lines.append(f"TY  - {_RIS_TYPE[entry_type(paper)]}")
        lines.append(f"T1  - {_flat(paper.title or '')}")
        for author in paper.authors:
            name = _flat(author)
            if not name:
                continue
            if is_author_marker(name):
                # RIS has no marker slot; keep the signal without inventing a person.
                lines.append("AU  - et al.")
                break
            parts = split_author(name)
            lines.append(f"AU  - {', '.join(parts) if parts else name}")
        if paper.year is not None:
            lines.append(f"PY  - {paper.year}")
        if paper.venue and _flat(paper.venue):
            lines.append(f"T2  - {_flat(paper.venue)}")
        if doi := doi_of(paper):
            lines.append(f"DO  - {doi}")
        if arxiv := arxiv_of(paper):
            lines.append(f"AN  - {arxiv}")
        if url := link(paper):
            lines.append(f"UR  - {url}")
        if paper.abstract and _flat(paper.abstract):
            lines.append(f"N2  - {_flat(paper.abstract)}")
        lines.append("ER  - ")
        lines.append("")
    return "\r\n".join(lines)
