"""Optional GROBID client and TEI normalisation (READ-05).

GROBID is never required. When ``GROBID_BASE_URL`` is set and reachable, the API sends the
stored PDF to ``/api/processFulltextDocument`` and normalises the returned TEI bibliography. Any
failure (connection, HTTP status, truncated/size, malformed XML, no entries) is reported to the
caller, which then uses the deterministic parser over the already parsed blocks instead.

No response body or extract is logged. Tests replace :func:`fetch_tei` with a local fake; no test
opens a socket to a real GROBID instance.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import httpx
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException

from researchos.config import Settings
from researchos.reference_analysis import ReferenceEntry

TEI_NS = "http://www.tei-c.org/ns/1.0"
PROCESS_PATH = "/api/processFulltextDocument"
MAX_TEI_BYTES = 4 * 1024 * 1024
MAX_GROBID_REFERENCES = 300


class GrobidError(Exception):
    """GROBID could not be used for this request. The caller falls back, never fails."""


@dataclass
class GrobidReference:
    number: int | None = None
    label: str | None = None
    authors: list[str] = field(default_factory=list)
    title: str | None = None
    venue: str | None = None
    year: int | None = None
    doi: str | None = None
    raw_text: str = ""
    page_no: int | None = None

    def to_entry(self) -> ReferenceEntry:
        doi_status = "missing"
        if self.doi:
            from researchos.reference_analysis import DOI_VALID

            doi_status = "unverified" if DOI_VALID.fullmatch(self.doi) else "invalid_format"
        missing = [
            name
            for name, value in (
                ("authors", self.authors),
                ("title", self.title),
                ("venue", self.venue),
                ("year", self.year),
                ("doi", self.doi),
            )
            if not value
        ]
        return ReferenceEntry(
            index=0,
            number=self.number,
            label=self.label,
            authors=self.authors,
            title=self.title,
            venue=self.venue,
            year=self.year,
            doi=self.doi,
            doi_status=doi_status,
            raw_text=self.raw_text,
            evidence=[],
            missing_fields=missing,
            page_no=self.page_no,
        )


def configured(settings: Settings) -> bool:
    return bool(settings.grobid_base_url.strip())


def fetch_tei(settings: Settings, pdf_path: Path) -> bytes:
    """POST the PDF and return a bounded TEI body. Raises :class:`GrobidError` on any doubt."""
    if not configured(settings):
        raise GrobidError("GROBID is not configured")
    url = settings.grobid_base_url.rstrip("/") + PROCESS_PATH
    chunks: list[bytes] = []
    try:
        with httpx.Client(
            timeout=settings.grobid_timeout_seconds, follow_redirects=False
        ) as client:
            with pdf_path.open("rb") as handle:
                with client.stream(
                    "POST",
                    url,
                    files={"input": (pdf_path.name, handle, "application/pdf")},
                    data={
                        "consolidateHeader": "1",
                        "consolidateCitations": "0",
                        "includeRawCitations": "1",
                    },
                    headers={"Accept": "application/xml"},
                ) as response:
                    if response.status_code != 200:
                        raise GrobidError(f"GROBID returned HTTP {response.status_code}")
                    total = 0
                    for chunk in response.iter_bytes():
                        total += len(chunk)
                        if total > MAX_TEI_BYTES:
                            raise GrobidError("GROBID response is too large")
                        chunks.append(chunk)
    except (httpx.HTTPError, OSError) as exc:
        raise GrobidError("GROBID is unreachable") from exc
    body = b"".join(chunks)
    if not body:
        raise GrobidError("GROBID returned an empty response")
    return body


def _text(element: ET.Element) -> str:
    return " ".join(part.strip() for part in element.itertext() if part and part.strip())


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _first(element: ET.Element, *names: str) -> ET.Element | None:
    """First direct or nested child with a local name, ignoring namespaces and flat TEI variants."""
    wanted = set(names)
    for child in element.iter():
        if child is element:
            continue
        if _local(child.tag) in wanted:
            return child
    return None


def _year(element: ET.Element) -> int | None:
    for date in element.iter():
        if _local(date.tag) != "date":
            continue
        raw = date.get("when") or date.get("from") or _text(date)
        digits = "".join(char for char in raw if char.isdigit())
        if len(digits) >= 4:
            return int(digits[:4])
    return None


def _doi(element: ET.Element) -> str | None:
    for idno in element.iter():
        if _local(idno.tag) != "idno":
            continue
        kind = (idno.get("type") or "").upper()
        value = _text(idno)
        if kind == "DOI" and value:
            return value.rstrip(".,;:)]}'\"")
    for ptr in element.iter():
        if _local(ptr.tag) != "ptr":
            continue
        target = (ptr.get("target") or "").strip()
        if "doi.org/" in target.lower():
            return target.rsplit("doi.org/", 1)[-1].rstrip(".,;:)]}'\"")
    return None


def _page(element: ET.Element) -> int | None:
    coords = element.get("coords") or ""
    if coords:
        first = coords.split(",", 1)[0].strip()
        if first.isdigit():
            return int(first)
    return None


def parse_tei(payload: bytes) -> list[GrobidReference]:
    """Normalise a TEI bibliography. Raises :class:`GrobidError` for malformed input."""
    if len(payload) > MAX_TEI_BYTES:
        raise GrobidError("GROBID response is too large")
    try:
        root = ET.fromstring(payload)
    except (ET.ParseError, DefusedXmlException) as exc:
        # defusedxml refuses DTDs and entity expansion; that is an unusable response too.
        raise GrobidError("GROBID returned malformed XML") from exc

    references: list[GrobidReference] = []
    seen: set[int] = set()
    for element in root.iter():
        if _local(element.tag) not in {"biblStruct", "bibl"}:
            continue
        if id(element) in seen:
            continue
        seen.add(id(element))
        raw = _text(element)
        if not raw:
            continue
        analytic = _first(element, "analytic")
        monogr = _first(element, "monogr")
        title_element = None
        venue_element = None
        if analytic is not None:
            title_element = _first(analytic, "title")
            if monogr is not None:
                venue_element = _first(monogr, "title")
        if title_element is None and monogr is not None:
            title_element = _first(monogr, "title")
        if venue_element is None:
            venue_element = _first(element, "title") if title_element is not None else None

        authors: list[str] = []
        for author in element.iter():
            if _local(author.tag) != "author":
                continue
            pers = _first(author, "persName")
            if pers is not None:
                surname = _first(pers, "surname")
                forename = _first(pers, "forename")
                given = _text(forename) if forename is not None else ""
                family = _text(surname) if surname is not None else _text(pers)
                name = f"{given} {family}".strip()
            else:
                name = _text(author)
            if name and name not in authors:
                authors.append(name)

        from researchos.reference_analysis import _entry_number

        number, label = _entry_number(raw)
        if number is None:
            import re

            marker = re.search(r"\[(\d{1,4})\]", raw)
            if marker:
                number, label = int(marker.group(1)), f"[{int(marker.group(1))}]"
        title = _text(title_element) if title_element is not None else None
        venue = _text(venue_element) if venue_element is not None else None
        if venue and title and venue == title:
            venue = None
        references.append(
            GrobidReference(
                number=number,
                label=label,
                authors=authors[:50],
                title=title or None,
                venue=venue or None,
                year=_year(element),
                doi=_doi(element),
                raw_text=raw,
                page_no=_page(element),
            )
        )
        # Keep one entry beyond the cap so the caller can distinguish a full list of exactly 300
        # from a response that really had more, and warn/flag truncation only in the latter case.
        if len(references) > MAX_GROBID_REFERENCES:
            break
    return references
