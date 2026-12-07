"""Reference-list parsing and in-text citation matching for one parsed PDF version (READ-05).

Everything here is deterministic and works on the blocks the parse already produced. A reference
entry is only ever a contiguous slice of real block text: ``raw_text`` is the exact
``"\\n".join`` of the slices in ``evidence``, so a caller can always quote it verbatim. Fields that
cannot be read from the entry stay ``None`` instead of being guessed.

An optional GROBID TEI result may be supplied by the API layer. It replaces the reference list,
but in-text markers still come from the parsed blocks, so every marker keeps block/page evidence.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import dataclass, field

# Bounds. The API refuses larger documents before calling in here; these keep a crafted block
# from turning into unbounded work.
MAX_REFERENCE_ENTRIES = 300
MAX_CITATION_MARKERS = 1000
MAX_MARKER_NUMBERS = 100
MAX_ENTRY_CHARS = 4000
MAX_AUTHORS = 50
MAX_WARNINGS = 20
MAX_RANGE_SPAN = 50
MAX_CITATION_NUMBER = 999

REFERENCE_HEADING = re.compile(
    r"^\s*(?:[0-9IVXivx]+\.?\s*)?"
    r"(references|bibliography|works cited|literature cited|参考文献|引用文献|參考文獻)"
    r"\s*[:：]?\s*$",
    re.IGNORECASE,
)
STOP_HEADING = re.compile(r"^\s*(appendix|appendices|supplementary|附录|附錄)\b", re.IGNORECASE)
REFERENCE_KINDS = frozenset({"reference", "bibliography"})

NUMERIC_ENTRY = re.compile(r"^\s*\[(\d{1,4})\]\s*")
DOTTED_ENTRY = re.compile(r"^\s*(\d{1,4})[.)]\s+")
UNNUMBERED_ENTRY = re.compile(r"^([A-Z][A-Za-z'’\-]+),\s*(?:[A-Z]\.|[A-Z][a-z])")

_NAME = r"[A-Z][A-Za-z'’\-]+"
_INITIALS = r"(?:[A-Z]\.\s*)+"
_AUTHOR_ITEM = (
    rf"(?:{_INITIALS}{_NAME}"
    rf"|{_NAME},\s*{_INITIALS}"
    rf"|{_NAME}\s+et\s+al\.?"
    rf"|{_NAME}\s+{_NAME})"
)
AUTHOR_LIST = re.compile(
    rf"^\s*(?P<authors>{_AUTHOR_ITEM}(?:(?:\s*,\s*|\s+and\s+|\s*&\s*){_AUTHOR_ITEM})*)\s*"
)
AUTHOR_ITEM = re.compile(_AUTHOR_ITEM)
DOI_CANDIDATE = re.compile(
    r"(?:doi:\s*|https?://(?:dx\.)?doi\.org/)?(10\.\d{1,}/[^\s\"'<>]+)", re.IGNORECASE
)
DOI_VALID = re.compile(r"^10\.\d{4,9}/[^\s]+$")
YEAR = re.compile(r"\b(19\d{2}|20\d{2})\b")

NUMERIC_MARKER = re.compile(r"\[([0-9][0-9\s,\-–—]*)\]")
PAREN_AUTHOR_YEAR = re.compile(
    r"\(([A-Z][A-Za-z'’\-]+"
    r"(?:(?:\s+et\s+al\.?)|(?:\s+(?:and|&)\s+[A-Z][A-Za-z'’\-]+))?"
    r")\s*,?\s*((?:19|20)\d{2}[a-z]?)\)"
)
NARRATIVE_AUTHOR_YEAR = re.compile(
    r"\b([A-Z][A-Za-z'’\-]+(?:\s+et\s+al\.?)?)\s+\(((?:19|20)\d{2}[a-z]?)\)"
)


@dataclass(frozen=True)
class Block:
    """The parts of a PaperBlock this analysis needs. ``id`` is None in pure unit tests."""

    id: uuid.UUID | None
    seq: int
    page_no: int
    kind: str
    text: str


@dataclass(frozen=True)
class Slice:
    """An exact [start, end) slice of one block."""

    block: Block
    start: int
    end: int

    @property
    def text(self) -> str:
        return self.block.text[self.start : self.end]


@dataclass
class ReferenceEntry:
    index: int
    number: int | None
    label: str | None
    authors: list[str]
    title: str | None
    venue: str | None
    year: int | None
    doi: str | None
    doi_status: str
    raw_text: str
    evidence: list[Slice]
    missing_fields: list[str] = field(default_factory=list)
    page_no: int | None = None


@dataclass
class Citation:
    raw_marker: str
    style: str  # "numeric" or "author_year"
    numbers: list[int]
    author_surname: str | None
    year: int | None
    block: Block
    start: int
    end: int
    reference_indices: list[int] = field(default_factory=list)
    confidence: str | None = None
    unresolved_numbers: list[int] = field(default_factory=list)
    ambiguous: bool = False

    @property
    def slice(self) -> Slice:
        return Slice(self.block, self.start, self.end)

    @property
    def matched(self) -> bool:
        return bool(self.reference_indices)


@dataclass
class Analysis:
    references: list[ReferenceEntry]
    citations: list[Citation]
    uncited_references: list[int]
    warnings: list[str]
    truncated: bool
    empty_reason: str | None
    reference_heading_found: bool


def _warn(warnings: list[str], message: str) -> None:
    if message not in warnings and len(warnings) < MAX_WARNINGS:
        warnings.append(message)


def _ascii(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", folded.lower())


def surname(author: str) -> str:
    """A deterministic surname key for matching: family name, folded to ASCII letters."""
    value = re.sub(r"\bet\s+al\.?", "", author, flags=re.IGNORECASE).strip()
    if not value:
        return ""
    if "," in value:
        family = value.split(",", 1)[0]
    else:
        words = value.split()
        family = words[-1] if words else ""
    return _ascii(family)


def _entry_number(text: str) -> tuple[int | None, str | None]:
    match = NUMERIC_ENTRY.match(text)
    if match:
        return int(match.group(1)), f"[{int(match.group(1))}]"
    match = DOTTED_ENTRY.match(text)
    if match:
        return int(match.group(1)), f"{int(match.group(1))}."
    return None, None


def _looks_like_entry_start(text: str) -> bool:
    if _entry_number(text)[0] is not None:
        return True
    return bool(UNNUMBERED_ENTRY.match(text) and YEAR.search(text))


def _line_ranges(text: str) -> list[tuple[int, int]]:
    return [(match.start(), match.end()) for match in re.finditer(r"[^\n]+", text)]


def _reference_region(
    blocks: list[Block],
) -> tuple[list[Block], bool, int | None, bool]:
    """The reference blocks, whether a heading was found, its seq, and whether they are kinded."""
    kinded = [block for block in blocks if block.kind in REFERENCE_KINDS]
    if kinded:
        # The parser already labelled these as references; no heading heuristic is needed.
        return kinded, True, None, True

    heading: Block | None = None
    for block in blocks:
        if REFERENCE_HEADING.fullmatch(block.text.strip()):
            heading = block
    if heading is not None:
        region: list[Block] = []
        for block in blocks:
            if block.seq <= heading.seq:
                continue
            if STOP_HEADING.match(block.text.strip()):
                break
            region.append(block)
        return region, True, heading.seq, False

    # No heading at all: accept a run of at least two adjacent numbered entries in the second
    # half of the document. Scanning from the halfway point ignores an earlier numbered heading
    # or list, and taking the run itself (not the first numbered block) keeps that earlier list
    # out of the reference region. Anything less would treat ordinary numbered sentences as refs.
    halfway = len(blocks) / 2
    for index in range(len(blocks) - 1):
        if index < halfway:
            continue
        if _entry_number(blocks[index].text)[0] is None:
            continue
        if _entry_number(blocks[index + 1].text)[0] is not None:
            return blocks[index:], False, None, False
    return [], False, None, False


def _slices_to_text(slices: list[Slice]) -> str:
    return "\n".join(item.text for item in slices)


def _entries_from_groups(groups: list[list[Slice]]) -> list[ReferenceEntry]:
    entries: list[ReferenceEntry] = []
    for group in groups[:MAX_REFERENCE_ENTRIES]:
        raw = _slices_to_text(group).strip()
        if not raw:
            continue
        entry = _parse_entry(raw, group)
        entry.index = len(entries) + 1
        entries.append(entry)
    return entries


def _split_entries(region: list[Block]) -> tuple[list[ReferenceEntry], bool]:
    """Split the region into entries by line and report whether a real entry was dropped."""
    groups: list[list[Slice]] = []
    current: list[Slice] = []
    overflow = False
    for block in region:
        if not block.text.strip():
            continue
        ranges = _line_ranges(block.text)
        if not ranges:
            continue
        for start, end in ranges:
            line = block.text[start:end]
            if not line.strip():
                continue
            if _looks_like_entry_start(line) and current:
                groups.append(current)
                current = []
                if len(groups) >= MAX_REFERENCE_ENTRIES:
                    # A further entry exists, so this is real truncation rather than a full list.
                    overflow = True
                    break
            if current and len(_slices_to_text(current)) + len(line) > MAX_ENTRY_CHARS:
                groups.append(current)
                current = []
                if len(groups) >= MAX_REFERENCE_ENTRIES:
                    overflow = True
                    break
            current.append(Slice(block, start, end))
        if overflow:
            break
    if current and not overflow:
        groups.append(current)
    return _entries_from_groups(groups), overflow


def _kinded_entries(region: list[Block]) -> tuple[list[ReferenceEntry], bool]:
    """Docling's reference/bibliography blocks are one entry each; do not re-split their text."""
    groups: list[list[Slice]] = []
    overflow = False
    for block in region:
        if not block.text.strip():
            continue
        if len(groups) >= MAX_REFERENCE_ENTRIES:
            overflow = True
            break
        ranges = [
            (start, end)
            for start, end in _line_ranges(block.text)
            if block.text[start:end].strip()
        ]
        if not ranges:
            continue
        groups.append([Slice(block, start, end) for start, end in ranges])
    return _entries_from_groups(groups), overflow


def _author_prefix(text: str) -> tuple[list[str], int]:
    """A leading author list and where it ends, or no authors and 0.

    The list must look like names (a comma, an initial, or ``et al.``) and must be followed by a
    sentence boundary. That keeps a title such as ``Deep Learning`` from being taken as authors.
    """
    match = AUTHOR_LIST.match(text)
    if match is None:
        return [], 0
    value = match.group("authors").strip()
    after = text[match.end() :]
    ends_at_boundary = value.endswith(".") or after.lstrip().startswith(".")
    if not value or len(value) > 300 or not ends_at_boundary:
        return [], 0
    lowered = value.lower()
    if any(
        lowered.startswith(prefix)
        for prefix in ("in ", "proceedings", "journal", "the ", "arxiv", "technical report")
    ):
        return [], 0
    if not (
        "," in value
        or re.search(r"\bet\s+al\b", value, re.IGNORECASE)
        or re.search(r"[A-Z]\.", value)
    ):
        return [], 0
    authors = [
        item.group(0).strip(" .,").strip()
        for item in AUTHOR_ITEM.finditer(value)
        if item.group(0).strip(" .,").strip()
    ]
    authors = [author for author in authors if len(author.split()) <= 6]
    if not authors:
        return [], 0
    return authors[:MAX_AUTHORS], match.end()


def _clean_venue(value: str) -> str | None:
    value = value.strip().strip(" .,;:")
    value = re.sub(r"^(in|at)\s+", "", value, flags=re.IGNORECASE).strip()
    value = re.sub(r"[\s,]+$", "", value)
    if not value or len(value) > 300 or not re.search(r"[A-Za-z一-鿿]", value):
        return None
    return value


def _parse_entry(raw: str, slices: list[Slice]) -> ReferenceEntry:
    number, label = _entry_number(raw)
    body = NUMERIC_ENTRY.sub("", raw, count=1)
    if body == raw:
        body = DOTTED_ENTRY.sub("", raw, count=1)
    body = body.strip()

    doi_match = DOI_CANDIDATE.search(body)
    doi = doi_match.group(1).rstrip(".,;:)]}'\"") if doi_match else None
    if doi is not None and not DOI_VALID.fullmatch(doi):
        doi_status = "invalid_format"
    elif doi is not None:
        doi_status = "unverified"
    else:
        doi_status = "missing"

    year_matches = list(YEAR.finditer(body))
    year = int(year_matches[-1].group(1)) if year_matches else None

    # Text used for field extraction: the DOI token is not part of authors/title/venue.
    field_body = DOI_CANDIDATE.sub("", body).strip()
    title_text = field_body
    authors, author_end = _author_prefix(field_body)
    if authors:
        title_text = field_body[author_end:].lstrip(" .")

    title: str | None
    quoted = re.match(r'^[“"](.+?)[”"]\s*[.,]?\s*(.*)$', title_text)
    if quoted:
        title = quoted.group(1).strip() or None
        remainder = quoted.group(2).strip()
    else:
        before_year = title_text
        if year_matches:
            year_position = YEAR.search(title_text)
            if year_position:
                before_year = title_text[: year_position.start()]
        sentences = _split_sentences(before_year)
        title = sentences[0] if sentences else None
        remainder = " ".join(sentences[1:]) if len(sentences) > 1 else ""

    venue = _clean_venue(remainder) if remainder else None
    if title is not None:
        cleaned_title = title.strip(" .,;:") or None
        title = (
            cleaned_title
            if cleaned_title is not None and len(cleaned_title) <= 500
            else None
        )
    if not authors:
        authors = []
    if not authors and not title:
        # Nothing could be separated safely; only the printed raw text is reported.
        title = None

    missing = []
    if not authors:
        missing.append("authors")
    if not title:
        missing.append("title")
    if not venue:
        missing.append("venue")
    if year is None:
        missing.append("year")
    if doi is None:
        missing.append("doi")

    return ReferenceEntry(
        index=0,
        number=number,
        label=label,
        authors=authors,
        title=title,
        venue=venue,
        year=year,
        doi=doi,
        doi_status=doi_status,
        raw_text=raw,
        evidence=slices,
        missing_fields=missing,
        page_no=slices[0].block.page_no if slices else None,
    )


def _split_sentences(value: str) -> list[str]:
    """Split on periods that follow a word of at least two letters, keeping initials intact."""
    value = value.strip()
    if not value:
        return []
    parts: list[str] = []
    start = 0
    for match in re.finditer(r"\.\s+", value):
        before = value[start : match.start()]
        word = re.search(r"([A-Za-z]+)$", before)
        token = word.group(1) if word else ""
        if len(token) >= 2:
            parts.append(before.strip())
            start = match.end()
    parts.append(value[start:].strip())
    return [part for part in parts if part]


def _numeric_numbers(inner: str) -> list[int] | None:
    numbers: list[int] = []
    for token in inner.split(","):
        token = token.strip()
        if not token:
            continue
        single = re.fullmatch(r"(\d{1,4})", token)
        if single:
            value = int(single.group(1))
            if not 1 <= value <= MAX_CITATION_NUMBER:
                return None
            numbers.append(value)
            continue
        span = re.fullmatch(r"(\d{1,4})\s*[-–—]\s*(\d{1,4})", token)
        if not span:
            return None
        low, high = int(span.group(1)), int(span.group(2))
        # A range is inclusive: low..high holds high - low + 1 numbers, so at most 50 means
        # high - low < 50 (i.e. reject a 51-number span).
        if not 1 <= low <= high <= MAX_CITATION_NUMBER or high - low >= MAX_RANGE_SPAN:
            return None
        numbers.extend(range(low, high + 1))
    if not numbers or len(numbers) > MAX_MARKER_NUMBERS:
        return None
    return list(dict.fromkeys(numbers))


def _detect_citations(
    blocks: list[Block], reference_seqs: set[int]
) -> tuple[list[Citation], bool]:
    found: list[Citation] = []
    overflow = False
    for block in sorted(blocks, key=lambda item: item.seq):
        if block.seq in reference_seqs or block.kind in REFERENCE_KINDS:
            continue
        block_found: list[Citation] = []
        taken: list[tuple[int, int]] = []
        for match in NUMERIC_MARKER.finditer(block.text):
            numbers = _numeric_numbers(match.group(1))
            if numbers is None:
                continue
            block_found.append(
                Citation(
                    raw_marker=match.group(0),
                    style="numeric",
                    numbers=numbers,
                    author_surname=None,
                    year=None,
                    block=block,
                    start=match.start(),
                    end=match.end(),
                )
            )
            taken.append((match.start(), match.end()))
        for pattern in (PAREN_AUTHOR_YEAR, NARRATIVE_AUTHOR_YEAR):
            for match in pattern.finditer(block.text):
                if any(start <= match.start() < end for start, end in taken):
                    continue
                surname_value = re.split(r"\s+(?:et\s+al|and|&)", match.group(1))[0]
                year_value = int(match.group(2)[:4])
                block_found.append(
                    Citation(
                        raw_marker=match.group(0),
                        style="author_year",
                        numbers=[],
                        author_surname=surname_value,
                        year=year_value,
                        block=block,
                        start=match.start(),
                        end=match.end(),
                    )
                )
                taken.append((match.start(), match.end()))
        block_found.sort(key=lambda item: item.start)
        found.extend(block_found)
        if len(found) > MAX_CITATION_MARKERS:
            # At least one marker beyond the cap exists; keeping the block's own markers in
            # position order means the first 1000 are the true first 1000.
            overflow = True
            break
    found.sort(key=lambda item: (item.block.seq, item.start))
    return found[:MAX_CITATION_MARKERS], overflow


def _entry_surnames(entry: ReferenceEntry) -> set[str]:
    keys = {surname(author) for author in entry.authors}
    return {key for key in keys if key}


def _match(
    references: list[ReferenceEntry],
    citations: list[Citation],
    warnings: list[str],
) -> None:
    by_number: dict[int, list[int]] = {}
    for entry in references:
        if entry.number is not None:
            by_number.setdefault(entry.number, []).append(entry.index)

    for citation in citations:
        if citation.style == "numeric":
            indices: list[int] = []
            unresolved: list[int] = []
            for number in citation.numbers:
                candidates = by_number.get(number, [])
                if candidates:
                    for index in candidates:
                        if index not in indices:
                            indices.append(index)
                else:
                    unresolved.append(number)
            citation.reference_indices = indices
            citation.unresolved_numbers = unresolved
            citation.confidence = "high" if indices else None
            continue

        if citation.year is None or not citation.author_surname:
            continue
        year_key = _ascii(citation.author_surname)
        with_year = [entry for entry in references if entry.year == citation.year]
        exact = [entry for entry in with_year if year_key in _entry_surnames(entry)]
        if len(with_year) == 1:
            # The year is unique: a surname agreement is high, a disagreement is medium.
            citation.reference_indices = [with_year[0].index]
            citation.confidence = "high" if exact else "medium"
        elif exact:
            # Several same-year entries and the surname picks one of them: not unique, so the
            # match is low confidence and the caller is warned.
            citation.reference_indices = [exact[0].index]
            citation.confidence = "low"
            citation.ambiguous = True
            _warn(warnings, "有多个同年的参考文献，作者-年份引用按条目顺序匹配第一条。")
        else:
            citation.ambiguous = True
            _warn(warnings, "有多个同年的参考文献，作者-年份引用无法唯一匹配。")


def analyse(
    blocks: list[Block],
    grobid_entries: list[ReferenceEntry] | None = None,
    *,
    grobid_warning: str | None = None,
) -> Analysis:
    """Detect references and citations. ``grobid_entries`` replaces the reference list only."""
    warnings: list[str] = []
    if grobid_warning:
        _warn(warnings, grobid_warning)

    # The parsed reference region is detected in both modes: even when GROBID supplies the
    # entries, its text must never be scanned as in-text citations.
    reference_blocks, heading_found, _heading_seq, kinded = _reference_region(blocks)
    reference_seqs = {block.seq for block in reference_blocks}
    reference_truncated = False
    if grobid_entries is None:
        if not heading_found and reference_blocks:
            _warn(warnings, "未找到参考文献标题，按文末编号条目推断参考文献区。")
        if kinded:
            references, reference_truncated = _kinded_entries(reference_blocks)
        else:
            references, reference_truncated = _split_entries(reference_blocks)
    else:
        # A GROBID payload with a 301st entry carries that overflow to us; only a real extra
        # entry counts as truncation, not a list that happens to be exactly 300 long.
        reference_truncated = len(grobid_entries) > MAX_REFERENCE_ENTRIES
        references = grobid_entries[:MAX_REFERENCE_ENTRIES]
        for position, entry in enumerate(references, start=1):
            entry.index = position
    if reference_truncated:
        _warn(warnings, "参考文献条目过多，已截断并只保留前 300 条。")

    citations, citations_truncated = _detect_citations(blocks, reference_seqs)
    if citations_truncated:
        _warn(warnings, "正文引文标记过多，已截断并只保留前 1000 个。")
    _match(references, citations, warnings)

    cited: set[int] = set()
    for citation in citations:
        cited.update(citation.reference_indices)
    uncited = [entry.index for entry in references if entry.index not in cited]

    if not references:
        empty_reason = "no_references"
    elif not blocks:
        empty_reason = "no_text"
    else:
        empty_reason = None

    truncated = reference_truncated or citations_truncated
    return Analysis(
        references=references,
        citations=citations,
        uncited_references=uncited,
        warnings=warnings,
        truncated=truncated,
        empty_reason=empty_reason,
        reference_heading_found=heading_found,
    )
