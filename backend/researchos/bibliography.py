"""Format project bibliographies using local Pandoc citeproc and pinned CSL styles."""

import json
import re
import subprocess
from pathlib import Path
from threading import BoundedSemaphore

from researchos.citations import (
    _flat,
    arxiv_of,
    doi_of,
    has_cjk,
    is_author_marker,
    link,
    split_author,
)
from researchos.config import get_settings
from researchos.errors import ApiError
from researchos.models import Paper

STYLES = {
    "apa": "apa.csl",
    "gbt7714-2015": "china-national-standard-gb-t-7714-2015-numeric.csl",
    "gbt7714-2025": "china-national-standard-gb-t-7714-2025-numeric.csl",
}
_STYLES_DIR = Path(__file__).with_name("csl_styles")
_RENDER_SLOT = BoundedSemaphore()
_MAX_INPUT_BYTES = 4 * 1024 * 1024


def _name(value: str) -> dict[str, str]:
    if parts := split_author(value):
        return {"family": parts[0], "given": parts[1]}
    return {"literal": value}


def _reference(paper: Paper) -> dict[str, object]:
    doi = doi_of(paper)
    arxiv = arxiv_of(paper)
    preprint = bool(arxiv) and not doi
    fields: dict[str, object] = {
        "id": str(paper.id),
        "type": "article" if preprint else "document",
        "title": _flat(paper.title or ""),
    }
    authors = [
        _name(name)
        for author in paper.authors
        if (name := _flat(author)) and not is_author_marker(name)
    ]
    if authors:
        fields["author"] = authors
    if paper.year is not None:
        fields["issued"] = {"date-parts": [[paper.year]]}
    if paper.venue and (venue := _flat(paper.venue)):
        fields["container-title"] = venue
    if doi:
        fields["DOI"] = doi
    if url := link(paper):
        fields["URL"] = url
    if preprint and arxiv:
        fields["archive"] = "arXiv"
        fields["number"] = arxiv
    return fields


def format_bibliography(papers: list[Paper], style: str) -> str:
    references = [_reference(paper) for paper in papers]
    payload = json.dumps(references, ensure_ascii=False).encode("utf-8")
    if len(payload) > _MAX_INPUT_BYTES:
        raise ApiError(422, "citation_data_too_large", "choose a smaller subset of papers")

    if not _RENDER_SLOT.acquire(blocking=False):
        raise ApiError(503, "citation_renderer_busy", "bibliography export is busy")
    try:
        output = subprocess.run(
            [
                get_settings().pandoc_binary,
                "--from=csljson",
                "--to=plain",
                "--sandbox",
                "--wrap=none",
                "--citeproc",
                f"--csl={_STYLES_DIR / STYLES[style]}",
            ],
            input=payload,
            capture_output=True,
            timeout=10,
            check=True,
        )
        rendered = output.stdout.decode("utf-8")
        if not rendered.strip():
            raise ValueError("Pandoc returned no bibliography")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ApiError(
            503, "citation_renderer_unavailable", "bibliography renderer unavailable"
        ) from exc
    finally:
        _RENDER_SLOT.release()
    return rendered


# --- Deterministic plain-text renderers ----------------------------------------------------
#
# `format_bibliography` above is the production path: Pandoc + the pinned CSL styles. The
# functions below are a small, dependency-free reference renderer for exact-output unit tests and
# offline/competition use. They intentionally cover only the metadata ResearchOS stores (title,
# authors, year, venue, DOI, arXiv ID); pages, volume, issue and publisher are not invented.


def _sentence(value: str) -> str:
    text = _flat(value)
    return text if not text or text[-1] in ".?!。！？" else text + "."


def _initials(given: str) -> str:
    rendered: list[str] = []
    for token in given.split():
        buffer = ""
        for piece in re.split(r"([-‐‑])", token):
            if piece in {"-", "‐", "‑"}:
                buffer += piece
                continue
            letters = [char for char in piece if char.isalpha()]
            if letters:
                buffer += letters[0].upper() + "."
        if buffer:
            rendered.append(buffer)
    return " ".join(rendered)


def _apa_name(value: str) -> str:
    name = _flat(value)
    parts = split_author(name)
    if parts is None:
        return name
    family, given = parts
    if has_cjk(given) or not any(char.isalpha() for char in given):
        return f"{family}, {given}"
    return f"{family}, {_initials(given)}"


def _apa_authors(authors: list[str]) -> str:
    names = [
        _apa_name(author) for author in authors if _flat(author) and not is_author_marker(author)
    ]
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]}, & {names[1]}"
    if len(names) <= 20:
        return ", ".join(names[:-1]) + f", & {names[-1]}"
    # APA 7: first 19, an ellipsis, then the final author.
    return ", ".join(names[:19]) + ", . . . " + names[-1]


def _apa_sort_key(paper: Paper) -> tuple[str, int, str]:
    first = next((a for a in paper.authors if _flat(a) and not is_author_marker(a)), "")
    return (
        _apa_name(first).casefold() if first else _flat(paper.title or "").casefold(),
        -1 if paper.year is None else paper.year,
        _flat(paper.title or "").casefold(),
    )


def _apa_entry(paper: Paper) -> str:
    authors = _apa_authors(list(paper.authors or []))
    # Latin initials already end in a period; a CJK or corporate name often does not.
    if authors and not authors.endswith("."):
        authors += "."
    year = f"({paper.year})." if paper.year is not None else "(n.d.)."
    title = _sentence(paper.title or "")
    if not title:
        return ""
    head = f"{authors} {year}" if authors else year
    parts = [head, title]
    if venue := _flat(paper.venue or ""):
        parts.append(_sentence(venue))
    if url := link(paper):
        parts.append(url)
    return " ".join(part for part in parts if part)


def _gbt_initials(given: str) -> str:
    letters: list[str] = []
    for token in re.split(r"[\s\-‐‑]+", given):
        token_letters = [char for char in token if char.isalpha()]
        if token_letters:
            letters.append(token_letters[0].upper())
    return " ".join(letters)


def _gbt_name(value: str, style: str) -> str:
    name = _flat(value)
    parts = split_author(name)
    if parts is None:
        return name
    family, given = parts
    if has_cjk(family) or has_cjk(given):
        return f"{family} {given}".strip()
    if style == "gbt7714-2015":
        family = family.upper()
    return f"{family} {_gbt_initials(given)}".strip()


def _gbt_authors(authors: list[str], style: str) -> str:
    names: list[str] = []
    marker = False
    for author in authors:
        name = _flat(author)
        if not name:
            continue
        if is_author_marker(name):
            marker = True
            break
        names.append(_gbt_name(name, style))
    if not names:
        return ""
    # The entry delimiter supplies the full stop: "et al. T", not "et al.. T".
    marker_text = "et al" if style == "gbt7714-2015" else "等"
    if len(names) >= 4:
        # The pinned styles use et-al-min=4 / et-al-use-first=3.
        names = names[:3] + [marker_text]
    elif marker:
        names.append(marker_text)
    delimiter = ", " if style == "gbt7714-2015" else "，"
    return delimiter.join(names)


def _is_preprint(paper: Paper) -> bool:
    return bool(arxiv_of(paper)) and not bool(doi_of(paper))


def _gbt_entry(paper: Paper, number: int, style: str) -> str:
    authors = _gbt_authors(list(paper.authors or []), style)
    title = _flat(paper.title or "")
    if not title:
        return ""
    type_id = "A" if _is_preprint(paper) else "Z"
    medium = "OL" if link(paper) else ""
    marker = f"[{type_id}/{medium}]" if medium else f"[{type_id}]"
    parts: list[str] = []
    if authors:
        parts.append(authors)
    parts.append(f"{title}{marker}")

    venue = _flat(paper.venue or "")
    year = str(paper.year) if paper.year is not None else ""
    if venue and year:
        parts.append(f"{venue}{', ' if style == 'gbt7714-2015' else '，'}{year}")
    elif venue:
        parts.append(venue)
    elif year:
        parts.append(year)

    if doi := doi_of(paper):
        parts.append(f"DOI: {doi}" if style == "gbt7714-2015" else f"https://doi.org/{doi}")
    elif arxiv := arxiv_of(paper):
        parts.append(f"https://arxiv.org/abs/{arxiv}")
    return f"[{number}] " + ". ".join(parts) + "."


def format_bibliography_local(papers: list[Paper], style: str) -> str:
    """Exact, deterministic plain text with no Pandoc: APA 7 or GB/T 7714-2015/2025.

    APA sorts alphabetically, as the style requires. The GB/T numeric styles keep the input
    order and number the entries from one. Missing metadata is omitted; nothing is invented.
    """
    if style not in ("apa", "gbt7714-2015", "gbt7714-2025"):
        raise ApiError(422, "validation_error", "unknown citation style")
    if style == "apa":
        entries = [_apa_entry(paper) for paper in sorted(papers, key=_apa_sort_key)]
    else:
        entries = [_gbt_entry(paper, number, style) for number, paper in enumerate(papers, start=1)]
    rendered = [entry for entry in entries if entry]
    return "\n".join(rendered) + ("\n" if rendered else "")
